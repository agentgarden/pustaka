# Pustaka Cloud

Pustaka Cloud is the no-install way to use Pustaka. Add one connector to Claude or ChatGPT and sign in with GitHub. Your assistant can then fill and read your knowledge bases. Each one is a private GitHub repo **you own and create**. Pustaka Cloud is a go-between: it stores neither your wiki nor your GitHub tokens.

```text
Claude / ChatGPT
  ├─ Google Drive connector ──────── reads your original documents
  └─ Pustaka connector (…/mcp) ──── reads and writes the knowledge base
                                        │  sign in with GitHub
                                        ▼
                         your private repo, e.g. you/harbor-kb
```

The service runs no AI model. Your assistant does the reading and writing, and Pustaka validates the result and commits it to your repo as you.

## Use it

1. **Add the connector.**
   - **Claude:** open [Pustaka in the connector directory](https://claude.ai/directory/pustaka) and connect it.
   - **ChatGPT:** on the web, open [Plugins](https://chatgpt.com/plugins) → **+** → *Add custom MCP server*. Paste `https://pustaka.wiki/mcp`, choose OAuth, create the plugin and install it. OpenAI [lists this](https://help.openai.com/en/articles/12584461) for Business, Enterprise and Edu plans. In a Business workspace, an admin or owner has to add it.
   - **Hermes, Claude Code, Codex and other agents:** tell the agent *"Read https://pustaka.wiki/agents.md and connect Pustaka for me."*
2. **Create a repo** for the knowledge base: [new private repo](https://github.com/new?visibility=private&name=my-kb). Leave it empty.
3. **Sign in with GitHub** when your assistant asks. GitHub also asks which repositories Pustaka may open. Choose **Only select repositories** and pick that repo. Add more later in [your GitHub settings](https://github.com/settings/installations).
4. **Also enable the Google Drive connector** if your documents are in Drive.
5. **Ask:**

> Set up you/harbor-kb as a Pustaka knowledge base for "Harbor", with originals in this Drive folder: https://drive.google.com/drive/folders/…

> Ingest the documents in that Drive folder into harbor-kb, 10 at a time.

> Using Pustaka harbor-kb, what did we decide about pricing? Cite the pages.

> The Q1 plan changed in Drive. Update harbor-kb and tell me what changed.

> Check harbor-kb's sources against the Drive folder: what is new, changed or missing?

> Archive the 2025 pricing sheet in harbor-kb: it was replaced by the 2026 one.

The same repo works with [self-managed Pustaka](../README.md#quick-start). Clone it and open it in Claude Code or Codex at any time.

## Tools

| Tool | What it does |
| --- | --- |
| `pustaka_list` | your knowledge bases, among the repos you allowed |
| `pustaka_setup` | turn an empty repo you created into a knowledge base, optionally linked to a Drive folder |
| `wiki_index`, `wiki_search`, `wiki_read` | read a knowledge base (`kb: "owner/repo"`) |
| `wiki_ingest`, `wiki_update` | save source cards and pages. Each write is one commit, made as you |
| `wiki_sources`, `wiki_archive` | list all sources, retire one to the archive with a reason |

## Who can see what

- **Your GitHub permissions decide.** People who can read the repo can read the knowledge base. People who can push can change it. Share the repo on GitHub to share the knowledge base.
- **The service stores no pages and no GitHub tokens.** Pages are held in memory and dropped after 10 idle minutes. Before every answer Pustaka asks GitHub, as you, whether you still have access and whether anything changed. Your GitHub tokens are encrypted inside the token your AI app holds.
- **It does keep technical logs:** IP address, time, tool, repo name and duration. Details, including what an operator could see: [privacy policy](https://pustaka.wiki/privacy).
- **You choose the repositories.** Change them, or uninstall Pustaka, at https://github.com/settings/installations.
- **Limits:** 120 calls a minute, and 20 MB per knowledge base.
- **Beta:** free, and open to any GitHub account.

## If something goes wrong

| Message | What to do |
| --- | --- |
| `… is not on this Pustaka server's access list yet` | Only on servers limited with `PUSTAKA_ALLOWED_USERS`. Ask whoever runs that server. |
| Your account is missing when GitHub asks where to install | Pick the account or organization that owns the repo. For an organization, an owner may have to approve. |
| `This sign-in expired` | Start the connection again from Claude or ChatGPT. |
| `owner/repo already has other files` | Use an empty repo. A README, a license and a `.gitignore` are fine. |
| `no access to owner/repo` or `Pustaka may not write to owner/repo` | Check the name, then add the repo to Pustaka at https://github.com/settings/installations. |
| `you need write access to owner/repo` | Ask the repo owner for push access. You can still read. |
| `revision conflict` or `someone changed this knowledge base` | Ask your assistant to read the page again, merge and retry. |
| Anything else | Email support@pustaka.wiki, or [open an issue](https://github.com/agentgarden/pustaka/issues) without including private content. |

## Host your own

Pustaka Cloud is part of the open-source package. To run it on your own server:

1. **Create a GitHub App** at https://github.com/settings/apps/new:
   - Callback URL `https://<your-domain>/github/callback`, with **Request user authorization (OAuth) during installation** on and the webhook off.
   - Repository permissions: **Contents**, read and write. Nothing else.
   - Generate a client secret. The private key is not used.
2. **Install:** `python3 -m venv /opt/pustaka && /opt/pustaka/bin/pip install pustaka`.
3. **Create an environment file** (`chmod 600`):

   ```sh
   PUSTAKA_URL=https://<your-domain>
   PUSTAKA_KEY=…                       # from: /opt/pustaka/bin/python -m pustaka.cloud new-key
   PUSTAKA_MEMORY=/run/pustaka         # see step 4
   GITHUB_CLIENT_ID=…
   GITHUB_CLIENT_SECRET=…
   GITHUB_APP_SLUG=your-app            # from github.com/apps/your-app
   PUSTAKA_ALLOWED_USERS=alice,bob     # empty = any GitHub user
   PUSTAKA_CONTACT=you@example.org     # shown in /privacy; review that page before going public
   PORT=8791
   ```

4. **Run** `python -m pustaka.cloud` under systemd with `EnvironmentFile=` pointing at that file. These lines keep pages off the disk and away from other accounts:

   ```ini
   [Service]
   TemporaryFileSystem=/run/pustaka:mode=0700,uid=<service user id>,size=2G
   MemorySwapMax=0
   LimitCORE=0
   ```

5. **Put HTTPS in front.** For example, nginx `proxy_pass http://127.0.0.1:8791` with `proxy_buffering off`, and a certificate from certbot.
6. **Check it:** `curl https://<your-domain>/.well-known/oauth-protected-resource/mcp` returns JSON, and `POST /mcp` without a token returns `401`.

Each tool call logs one line with the tool, knowledge base, duration and outcome (`journalctl -u <service>`). Page content is not logged.

`PUSTAKA_DATA` (default `~/.local/share/pustaka-cloud`) holds only the registrations of AI apps. If it or `PUSTAKA_KEY` is lost, people connect again. Knowledge itself always lives in GitHub.
