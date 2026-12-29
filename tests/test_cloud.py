import asyncio
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import httpx
from mcp.server.auth.provider import AuthorizationCode, AuthorizationParams
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.auth import OAuthClientInformationFull
from starlette.testclient import TestClient

from pustaka.cloud import GitHubLogin, Repos, Server, Store, build, digest

URL = "https://pustaka.example.com"


class CloudAuth(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "db")
        self.auth = GitHubLogin(
            self.store, URL, "gh-client", "gh-secret", {"mpwh"}, "pustaka-cloud"
        )
        self.client = OAuthClientInformationFull(
            client_id="claude",
            redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
        )

    def run_async(self, coroutine):
        return asyncio.run(coroutine)

    def test_store_expiry(self):
        self.store.put("x", "k", {"a": 1}, ttl=-1)
        self.assertIsNone(self.store.get("x", "k"))
        self.store.put("x", "k", {"a": 1})
        self.assertEqual(self.store.get("x", "k"), {"a": 1})

    def test_authorize_sends_user_to_github(self):
        self.run_async(self.auth.register_client(self.client))
        self.assertEqual(
            self.run_async(self.auth.get_client("claude")).client_id, "claude"
        )
        params = AuthorizationParams(
            state="s",
            scopes=None,
            code_challenge="c" * 43,
            redirect_uri="https://claude.ai/api/mcp/auth_callback",
            redirect_uri_provided_explicitly=True,
            resource=f"{URL}/mcp",
        )
        target = urlsplit(self.run_async(self.auth.authorize(self.client, params)))
        query = parse_qs(target.query)
        self.assertEqual(target.netloc, "github.com")
        self.assertEqual(query["redirect_uri"], [f"{URL}/github/callback"])
        self.assertIsNotNone(self.store.get("pending", query["state"][0]))

    def test_tokens_issue_refresh_revoke(self):
        self.store.put("user", "mpwh", {"token": "gh", "id": 1, "name": "M"})
        code = AuthorizationCode(
            code="c",
            scopes=["pustaka"],
            expires_at=9e9,
            client_id="claude",
            code_challenge="c" * 43,
            redirect_uri="https://claude.ai/cb",
            redirect_uri_provided_explicitly=True,
            subject="mpwh",
        )
        self.store.put("code", "c", code.model_dump(mode="json"))
        loaded = self.run_async(self.auth.load_authorization_code(self.client, "c"))
        token = self.run_async(
            self.auth.exchange_authorization_code(self.client, loaded)
        )
        self.assertIsNone(self.store.get("code", "c"))
        self.assertIsNone(self.store.get("access", token.access_token))  # stored hashed
        access = self.run_async(self.auth.load_access_token(token.access_token))
        self.assertEqual((access.subject, access.resource), ("mpwh", f"{URL}/mcp"))
        refresh = self.run_async(
            self.auth.load_refresh_token(self.client, token.refresh_token)
        )
        renewed = self.run_async(
            self.auth.exchange_refresh_token(self.client, refresh, [])
        )
        self.assertIsNone(self.store.get("refresh", digest(token.refresh_token)))
        self.assertIsNotNone(
            self.run_async(self.auth.load_access_token(renewed.access_token))
        )
        self.run_async(self.auth.revoke_token(access))
        self.assertIsNone(
            self.run_async(self.auth.load_access_token(token.access_token))
        )
        self.store.delete("user", "mpwh")  # signed-out users lose access
        self.assertIsNone(
            self.run_async(self.auth.load_access_token(renewed.access_token))
        )
        other = OAuthClientInformationFull(
            client_id="other", redirect_uris=["https://x.example/cb"]
        )
        self.assertIsNone(
            self.run_async(self.auth.load_refresh_token(other, renewed.refresh_token))
        )


class GitHubApp(unittest.TestCase):
    """Sign-in and token renewal against a fake GitHub."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = build(URL, "id", "secret", Path(temp.name), {"mpwh"}, 8791)
        self.auth = self.app._auth_server_provider
        self.store = self.auth.store
        self.installed, self.login, self.refused, self.calls = 0, "mpwh", False, []
        fake = httpx.MockTransport(self.github)
        client = httpx.AsyncClient
        for name, replacement in {
            "AsyncClient": lambda **kw: client(transport=fake, **kw),
            "post": lambda url, timeout, **kw: httpx.Client(transport=fake).post(
                url, **kw
            ),
        }.items():
            patch = mock.patch(f"pustaka.cloud.httpx.{name}", replacement)
            patch.start()
            self.addCleanup(patch.stop)
        self.web = TestClient(self.app.streamable_http_app(), follow_redirects=False)

    def github(self, request):
        self.calls.append(request.url.path)
        if request.url.path == "/login/oauth/access_token":
            if self.refused:
                return httpx.Response(200, json={"error": "bad_refresh_token"})
            token = {"access_token": "new", "refresh_token": "r2", "expires_in": 28800}
            return httpx.Response(200, json=token)
        if request.url.path == "/user":
            return httpx.Response(200, json={"login": self.login, "id": 1})
        return httpx.Response(200, json={"total_count": self.installed})

    def start(self):
        params = AuthorizationParams(
            state="theirs",
            scopes=None,
            code_challenge="c" * 43,
            redirect_uri="https://claude.ai/cb",
            redirect_uri_provided_explicitly=True,
        )
        client = OAuthClientInformationFull(
            client_id="claude", redirect_uris=["https://claude.ai/cb"]
        )
        target = asyncio.run(self.auth.authorize(client, params))
        return parse_qs(urlsplit(target).query)["state"][0]

    def test_first_sign_in_chooses_repositories(self):
        reply = self.web.get(f"/github/callback?code=a&state={self.start()}")
        target = urlsplit(reply.headers["location"])
        self.assertEqual(target.path, "/apps/pustaka-cloud/installations/new")
        self.assertIsNone(self.store.get("user", "mpwh"))
        reply = self.web.get(
            f"/github/callback?code=b&installation_id=1&setup_action=install&{target.query}"
        )
        self.assertTrue(reply.headers["location"].startswith("https://claude.ai/cb?"))
        self.assertEqual(self.store.get("user", "mpwh")["refresh"], "r2")

    def test_later_sign_ins_skip_the_choice(self):
        self.installed = 1
        reply = self.web.get(f"/github/callback?code=a&state={self.start()}")
        self.assertTrue(reply.headers["location"].startswith("https://claude.ai/cb?"))

    def test_strangers_are_refused(self):
        self.login = "stranger"
        reply = self.web.get(f"/github/callback?code=a&state={self.start()}")
        self.assertEqual(reply.status_code, 403)
        self.assertIsNone(self.store.get("user", "stranger"))

    def test_github_token_is_renewed_once(self):
        user = {"token": "old", "refresh": "r1", "id": 1, "name": "M"}
        self.store.put("user", "mpwh", {**user, "expires": time.time() + 9999})
        self.assertEqual(self.auth.user("mpwh")["token"], "old")
        self.store.put("user", "mpwh", {**user, "expires": time.time() + 60})
        threads = [
            threading.Thread(target=self.auth.user, args=("mpwh",)) for _ in range(5)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(self.calls, ["/login/oauth/access_token"])
        self.assertEqual(self.auth.user("mpwh")["token"], "new")

    def test_ended_sign_in_is_forgotten(self):
        self.refused = True
        user = {"token": "old", "refresh": "r1", "expires": 1, "id": 1, "name": "M"}
        self.store.put("user", "mpwh", user)
        with self.assertRaisesRegex(ValueError, "sign in again"):
            self.auth.user("mpwh")
        self.assertIsNone(self.store.get("user", "mpwh"))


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
            raise ValueError("revision conflict")

        with self.assertLogs("pustaka.cloud") as logs:
            with self.assertRaises(ToolError):
                await app.call_tool("save", {"kb": "a/a", "body": "private"})
            with self.assertRaises(ToolError):
                await app.call_tool("save", {"kb": "a/a", "body": ["private"]})
        self.assertIn("error ValueError: 'revision conflict'", logs.output[0])
        self.assertIn("error ValidationError", logs.output[1])
        self.assertNotIn("private", "".join(logs.output))

    async def test_tool_schemas_survive_wrapping(self):
        with tempfile.TemporaryDirectory() as temp:
            app = build(URL, "id", "secret", Path(temp), set(), 8791)
            tools = {tool.name: tool for tool in await app.list_tools()}
        self.assertEqual(len(tools), 9)
        self.assertEqual(
            tools["wiki_archive"].inputSchema["required"], ["kb", "id", "reason"]
        )
        self.assertTrue(tools["wiki_read"].description.startswith("Read one page"))

    async def test_every_tool_is_annotated(self):
        with tempfile.TemporaryDirectory() as temp:
            app = build(URL, "id", "secret", Path(temp), set(), 8791)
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


class CloudCleanup(unittest.TestCase):
    """The privacy policy promises these deletions."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_lapsed_users_are_forgotten(self):
        store = Store(self.root / "db")
        for login in ("active", "lapsed", "signing-in"):
            store.put("user", login, {"token": "gh"})
        store.put("refresh", "a", {"subject": "active"}, ttl=60)
        store.put("refresh", "b", {"subject": "lapsed"}, ttl=-1)
        store.put("code", "c", {"subject": "signing-in"}, ttl=60)
        store.cleanup()
        self.assertIsNotNone(store.get("user", "active"))
        self.assertIsNotNone(store.get("user", "signing-in"))
        self.assertIsNone(store.get("user", "lapsed"))
        rows = store.db.execute("select count(*) from kv where key = 'b'").fetchone()
        self.assertEqual(rows, (0,))

    def test_unused_copies_are_deleted(self):
        repos = Repos(self.root)
        for name in ("a__used", "a__old__name"):
            (self.root / name / "wiki").mkdir(parents=True)
        os.utime(self.root / "a__old__name", (0, 0))
        repos.cleanup()
        self.assertEqual([p.name for p in self.root.iterdir()], ["a__used"])

    def test_privacy_page(self):
        app = build(
            URL, "id", "secret", self.root, set(), 8791, contact="help@example.org"
        )
        page = TestClient(app.streamable_http_app()).get("/privacy")
        self.assertEqual(page.status_code, 200)
        self.assertIn('href="mailto:help@example.org"', page.text)
        self.assertNotIn("{", page.text.split("</style>")[1])
