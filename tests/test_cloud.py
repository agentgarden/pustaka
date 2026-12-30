import asyncio
import base64
import io
import json
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import httpx
from cryptography.fernet import Fernet
from mcp.server.auth.provider import AuthorizationParams, TokenError
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.auth import OAuthClientInformationFull
from starlette.testclient import TestClient

from pustaka.cloud import CloudError, Proxy, Server, Store, build

URL = "https://pustaka.example.com"
CLIENT = OAuthClientInformationFull(
    client_id="claude", redirect_uris=["https://claude.ai/cb"]
)


def make(root, **options):
    root = Path(root)
    key = Fernet.generate_key()
    return build(URL, key, "id", "secret", root / "data", root / "memory", **options)


class FakeGitHub:
    """Repositories as {path: bytes}, one commit number each, and who may do what."""

    def __init__(self):
        self.repos, self.readers, self.writers = {}, {"alice", "bob"}, {"alice"}
        self.downloads, self.lag = 0, None

    def commit(self, kb, files):
        self.repos.setdefault(kb, []).append(files)

    def __call__(self, request):
        path, user = request.url.path, request.headers["authorization"].split()[1]
        if path == "/graphql":
            return self.graphql(user, json.loads(request.content)["variables"])
        _, _, owner, name, *rest = path.split("/", 5)
        kb, rest = f"{owner}/{name}", "/".join(rest)
        if user not in self.readers or kb not in self.repos:
            return httpx.Response(404)
        commits = self.repos[kb]
        if not rest:
            return httpx.Response(200, json={"default_branch": "main"})
        if rest.startswith("contents/"):
            if request.method == "PUT":
                self.commit(kb, {rest[9:]: b"# readme"})
                return httpx.Response(201, json={"commit": {"sha": "1"}})
            names = [{"name": n} for n in commits[-1]] if commits else None
            return httpx.Response(200 if names else 404, json=names)
        if rest == "commits/HEAD":
            if not commits:
                return httpx.Response(409)
            tag = f"{self.lag or len(commits)}"
            if request.headers.get("if-none-match") == tag:
                return httpx.Response(304)
            return httpx.Response(200, text=tag, headers={"etag": tag})
        self.downloads += 1
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as archive:
            for file, text in commits[int(rest.split("/")[1]) - 1].items():
                item = tarfile.TarInfo(f"repo-abc/{file}")
                item.size = len(text)
                archive.addfile(item, io.BytesIO(text))
        return httpx.Response(200, content=data.getvalue())

    def graphql(self, user, variables):
        change = variables["input"]
        kb = change["branch"]["repositoryNameWithOwner"]
        if user not in self.writers:
            return httpx.Response(200, json={"errors": [{"type": "FORBIDDEN"}]})
        if change["expectedHeadOid"] != str(len(self.repos[kb])):
            return httpx.Response(200, json={"errors": [{"type": "STALE_DATA"}]})
        files = dict(self.repos[kb][-1])
        for item in change["fileChanges"]["additions"]:
            files[item["path"]] = base64.b64decode(item["contents"])
        for item in change["fileChanges"]["deletions"]:
            del files[item["path"]]
        self.commit(kb, files)
        oid = {"commit": {"oid": str(len(self.repos[kb]))}}
        return httpx.Response(200, json={"data": {"createCommitOnBranch": oid}})


class CloudProxy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.memory = Path(temp.name) / "memory"
        self.github = FakeGitHub()
        self.proxy = Proxy(self.memory, "https://install.example")
        self.proxy.http = httpx.Client(transport=httpx.MockTransport(self.github))
        self.github.repos["alice/kb"] = []
        self.proxy.setup("alice/kb", "alice", "Harbor", None)

    def ingest(self, name="hours", user="alice", **fields):
        return self.proxy.write(
            "alice/kb",
            user,
            "ingest",
            id=f"src-{name}",
            title=name,
            body="Open at nine.",
            provider="local",
            source_id=name,
            locator=name,
            **fields,
        )

    def test_setup_makes_a_working_knowledge_base(self):
        files = self.github.repos["alice/kb"][-1]
        self.assertIn("README.md", files)
        self.assertIn(".claude/skills/pustaka/SKILL.md", files)
        index = self.proxy.read("alice/kb", "alice", "index")
        self.assertEqual(index["name"], "Harbor")
        with self.assertRaisesRegex(CloudError, "already a knowledge base"):
            self.proxy.setup("alice/kb", "alice", "Again", None)
        self.github.repos["alice/code"] = [{"main.py": b""}]
        with self.assertRaisesRegex(CloudError, "other files"):
            self.proxy.setup("alice/code", "alice", "Code", None)

    def test_each_write_is_one_commit(self):
        commits = self.github.repos["alice/kb"]
        count = len(commits)
        self.ingest()
        self.assertEqual(len(commits), count + 1)
        self.assertIn(b"Open at nine", commits[-1]["wiki/sources/src-hours.md"])
        self.assertIn("README.md", commits[-1])
        page = self.proxy.read("alice/kb", "alice", "read", "src-hours")
        self.assertEqual(self.ingest(etag=page["etag"])["changed"], False)
        self.assertEqual(len(commits), count + 1)
        self.proxy.write("alice/kb", "alice", "archive", id="src-hours", reason="old")
        self.assertNotIn("wiki/sources/src-hours.md", commits[-1])
        self.assertIn("wiki/archive/sources/src-hours.md", commits[-1])

    def test_reads_reuse_memory_until_github_changes(self):
        self.ingest()
        self.proxy.read("alice/kb", "alice", "index")
        downloads = self.github.downloads
        self.proxy.read("alice/kb", "bob", "index")
        self.assertEqual(self.github.downloads, downloads)
        files = dict(self.github.repos["alice/kb"][-1])
        name = "wiki/sources/src-hours.md"
        files[name] = files[name].replace(b"nine", b"ten")
        self.github.commit("alice/kb", files)
        page = self.proxy.read("alice/kb", "bob", "read", "src-hours")
        self.assertIn("ten", page["markdown"])
        self.assertEqual(self.github.downloads, downloads + 1)

    def test_github_decides_on_every_call(self):
        self.proxy.read("alice/kb", "bob", "index")
        with self.assertRaisesRegex(CloudError, "may not write"):
            self.ingest(user="bob")
        self.assertEqual(self.proxy.read("alice/kb", "bob", "sources")["sources"], [])
        self.github.readers.remove("bob")  # still in memory, no longer allowed
        with self.assertRaisesRegex(CloudError, "no access"):
            self.proxy.read("alice/kb", "bob", "index")

    def test_late_answers_do_not_undo_a_write(self):
        self.ingest("one")
        self.github.lag = len(self.github.repos["alice/kb"]) - 1
        self.ingest("two")
        found = self.proxy.read("alice/kb", "alice", "sources")["sources"]
        self.assertEqual(len(found), 2)

    def test_concurrent_commit_is_refused(self):
        self.proxy.read("alice/kb", "alice", "index")
        head = self.proxy.head

        def someone_else_first(kb, token, repo):
            result = head(kb, token, repo)
            self.github.commit(kb, dict(self.github.repos[kb][-1]))
            return result

        with mock.patch.object(self.proxy, "head", someone_else_first):
            with self.assertRaisesRegex(CloudError, "same time"):
                self.ingest()
        self.assertEqual(self.ingest()["changed"], True)

    def test_large_repositories_are_refused(self):
        with mock.patch("pustaka.cloud.MAX_BYTES", 1000):
            with self.assertRaisesRegex(CloudError, "too large"):
                self.proxy.read("alice/kb", "alice", "index")

    def test_full_memory_drops_the_least_used(self):
        self.github.repos["alice/two"] = [self.github.repos["alice/kb"][-1]]
        self.proxy.read("alice/kb", "alice", "index")
        with mock.patch("pustaka.cloud.MAX_MEMORY", 1000):
            self.proxy.read("alice/two", "alice", "index")
        self.assertIsNone(self.proxy.repos["alice/kb"].path)
        self.assertIsNotNone(self.proxy.repos["alice/two"].path)
        self.assertEqual(self.proxy.read("alice/kb", "alice", "index")["name"], "Harbor")

    def test_idle_pages_leave_memory(self):
        self.proxy.read("alice/kb", "alice", "index")
        self.proxy.cleanup()
        self.assertEqual(len(list(self.memory.iterdir())), 1)
        with mock.patch("pustaka.cloud.IDLE_TTL", -1):
            self.proxy.cleanup()
        self.assertEqual(list(self.memory.iterdir()), [])
        self.assertEqual(self.proxy.repos, {})
        self.assertEqual(
            self.proxy.read("alice/kb", "alice", "index")["name"], "Harbor"
        )


class SignIn(unittest.IsolatedAsyncioTestCase):
    """Sign-in, renewal and revocation against a fake GitHub."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.app = make(self.root, allowed={"mpwh"})
        self.auth = self.app._auth_server_provider
        self.installed, self.login, self.calls, self.issued = 0, "mpwh", [], 0
        client, fake = httpx.AsyncClient, httpx.MockTransport(self.github)
        patch = mock.patch(
            "pustaka.cloud.httpx.AsyncClient",
            lambda **options: client(transport=fake, **options),
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.web = TestClient(self.app.streamable_http_app(), follow_redirects=False)

    def github(self, request):
        self.calls.append(f"{request.method} {request.url.path}")
        if request.url.path == "/login/oauth/access_token":
            form = parse_qs(request.content.decode())
            if form.get("refresh_token", ["ghr-1"]) != [f"ghr-{self.issued or 1}"]:
                return httpx.Response(200, json={"error": "bad_refresh_token"})
            self.issued += 1
            token = {
                "access_token": f"ghu-{self.issued}",
                "refresh_token": f"ghr-{self.issued}",
                "expires_in": 28800,
            }
            return httpx.Response(200, json=token)
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": self.login, "id": 1})
        return httpx.Response(200, json={"total_count": self.installed})

    async def start(self):
        params = AuthorizationParams(
            state="theirs",
            scopes=None,
            code_challenge="c" * 43,
            redirect_uri="https://claude.ai/cb",
            redirect_uri_provided_explicitly=True,
        )
        target = urlsplit(await self.auth.authorize(CLIENT, params))
        query = parse_qs(target.query)
        self.assertEqual(target.netloc, "github.com")
        self.assertEqual(query["redirect_uri"], [f"{URL}/github/callback"])
        return query["state"][0]

    async def sign_in(self):
        self.installed = 1
        state = await self.start()
        reply = self.web.get(f"/github/callback?code=a&state={state}")
        code = parse_qs(urlsplit(reply.headers["location"]).query)["code"][0]
        grant = await self.auth.load_authorization_code(CLIENT, code)
        return await self.auth.exchange_authorization_code(CLIENT, grant), grant

    async def test_first_sign_in_chooses_repositories(self):
        reply = self.web.get(f"/github/callback?code=a&state={await self.start()}")
        target = urlsplit(reply.headers["location"])
        self.assertEqual(target.path, "/apps/pustaka-cloud/installations/new")
        reply = self.web.get(
            f"/github/callback?code=b&installation_id=1&setup_action=install&{target.query}"
        )
        self.assertTrue(reply.headers["location"].startswith("https://claude.ai/cb?"))

    async def test_strangers_are_refused(self):
        self.login = "stranger"
        reply = self.web.get(f"/github/callback?code=a&state={await self.start()}")
        self.assertEqual(reply.status_code, 403)

    async def test_tokens_carry_github_access_encrypted(self):
        token, grant = await self.sign_in()
        access = await self.auth.load_access_token(token.access_token)
        self.assertEqual((access.subject, access.resource), ("mpwh", f"{URL}/mcp"))
        self.assertEqual(access.claims, {"github": "ghu-1"})
        self.assertNotIn("ghu-1", token.access_token)
        self.assertIsNone(await self.auth.load_access_token(token.refresh_token))
        self.assertIsNone(await self.auth.load_access_token("x" + token.access_token))
        with self.assertRaises(TokenError):  # a code works once
            await self.auth.exchange_authorization_code(CLIENT, grant)
        self.auth.allowed = {"someone-else"}
        self.assertIsNone(await self.auth.load_access_token(token.access_token))

    async def test_nothing_of_the_user_is_on_disk(self):
        token, _ = await self.sign_in()
        stored = b"".join(p.read_bytes() for p in self.root.rglob("*") if p.is_file())
        self.assertIn(b"claude.ai", stored)  # the app's registration
        for secret in ("ghu-1", "ghr-1", "mpwh", token.access_token):
            self.assertNotIn(secret.encode(), stored)

    async def test_renewal_survives_asking_twice(self):
        token, _ = await self.sign_in()
        renewal = await self.auth.load_refresh_token(CLIENT, token.refresh_token)
        first, second = await asyncio.gather(
            self.auth.exchange_refresh_token(CLIENT, renewal, []),
            self.auth.exchange_refresh_token(CLIENT, renewal, []),
        )
        self.assertEqual(first, second)
        access = await self.auth.load_access_token(first.access_token)
        self.assertEqual(access.claims, {"github": "ghu-2"})
        self.auth.memory = Store()  # minutes later, the used token is worthless
        with self.assertRaises(TokenError):
            await self.auth.exchange_refresh_token(CLIENT, renewal, [])
        other = CLIENT.model_copy(update={"client_id": "other"})
        self.assertIsNone(
            await self.auth.load_refresh_token(other, first.refresh_token)
        )

    async def test_revoking_ends_the_github_token(self):
        token, _ = await self.sign_in()
        await self.auth.revoke_token(
            await self.auth.load_access_token(token.access_token)
        )
        self.assertEqual(self.calls[-1], "DELETE /applications/id/token")

    async def test_privacy_page(self):
        app = make(self.root, contact="help@example.org")
        page = TestClient(app.streamable_http_app()).get("/privacy")
        self.assertIn('href="mailto:help@example.org"', page.text)
        self.assertNotIn("{", page.text.split("</style>")[1])

    async def test_agent_instructions(self):
        app = make(self.root)
        page = TestClient(app.streamable_http_app()).get("/agents.md")
        self.assertTrue(page.headers["content-type"].startswith("text/plain"))
        self.assertIn("/mcp --auth oauth", page.text)
        self.assertNotIn("{", page.text)


class CloudStore(unittest.TestCase):
    def test_expiry(self):
        store = Store()
        store.put("x", "old", {"a": 1}, ttl=-1)
        self.assertIsNone(store.get("x", "old"))
        store.put("x", "new", {"a": 1}, ttl=60)
        store.cleanup()
        self.assertEqual(
            store.db.execute("select count(*) from kv").fetchone(), (1,)
        )
        self.assertEqual(store.pop("x", "new"), {"a": 1})
        self.assertIsNone(store.pop("x", "new"))


class CloudTools(unittest.IsolatedAsyncioTestCase):
    async def test_calls_run_in_parallel(self):
        app = Server("test")
        both = threading.Barrier(2, timeout=5)  # breaks unless two calls overlap

        @app.tool()
        def meet(kb: str) -> str:
            both.wait()
            return kb

        with self.assertLogs("pustaka.cloud") as logs:
            await asyncio.gather(
                app.call_tool("meet", {"kb": "a/a"}),
                app.call_tool("meet", {"kb": "b/b"}),
            )
        self.assertEqual(len(logs.output), 2)
        self.assertTrue(all(line.endswith(" ok") for line in logs.output))

    async def test_calls_are_limited(self):
        app = Server("test")
        @app.tool()
        def ping() -> str:
            return "ok"

        with mock.patch("pustaka.cloud.CALLS_PER_MINUTE", 2):
            await app.call_tool("ping", {})
            await app.call_tool("ping", {})
            with self.assertRaisesRegex(ToolError, "2 calls a minute"):
                await app.call_tool("ping", {})

    async def test_failures_are_logged_without_content(self):
        app = Server("test")

        @app.tool()
        def save(kb: str, body: str) -> str:
            raise CloudError("no access") if body == "a" else ValueError("private")

        with self.assertLogs("pustaka.cloud") as logs:
            with self.assertRaises(ToolError):
                await app.call_tool("save", {"kb": "a/a", "body": "a"})
            with self.assertRaises(ToolError):
                await app.call_tool("save", {"kb": "a/a", "body": "private"})
            with self.assertRaises(ToolError):
                await app.call_tool("save", {"kb": "a/a", "body": ["private"]})
        self.assertIn("error CloudError: 'no access'", logs.output[0])
        self.assertTrue(logs.output[1].endswith("error ValueError"))
        self.assertTrue(logs.output[2].endswith("error ValidationError"))
        self.assertNotIn("private", "".join(logs.output))

    async def test_tool_schemas_survive_wrapping(self):
        with tempfile.TemporaryDirectory() as temp:
            app = make(temp)
            tools = {tool.name: tool for tool in await app.list_tools()}
        self.assertEqual(len(tools), 9)
        self.assertEqual(
            tools["wiki_archive"].inputSchema["required"], ["kb", "id", "reason"]
        )
        self.assertTrue(tools["wiki_read"].description.startswith("Read one page"))

    async def test_every_tool_is_annotated(self):
        with tempfile.TemporaryDirectory() as temp:
            app = make(temp)
            tools = await app.list_tools()
        reading = {t.name for t in tools if t.annotations.readOnlyHint}
        self.assertEqual(
            reading,
            {"pustaka_list", "wiki_index", "wiki_search", "wiki_read", "wiki_sources"},
        )
        for tool in tools:
            self.assertTrue(tool.title)
            if tool.name not in reading:
                self.assertIsNotNone(tool.annotations.destructiveHint)
