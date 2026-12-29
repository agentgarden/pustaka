import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mcp.server.auth.provider import AuthorizationCode, AuthorizationParams
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.auth import OAuthClientInformationFull

from pustaka.cloud import GitHubLogin, Server, Store, build, digest

URL = "https://pustaka.example.com"


class CloudAuth(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "db")
        self.auth = GitHubLogin(self.store, URL, "gh-client", "gh-secret", {"mpwh"})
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
