# Claude Connectors Directory listing

Live at [claude.ai/directory/pustaka](https://claude.ai/directory/pustaka) since 2026-12-30. These are the answers for the [developer portal](https://claude.ai/directory/manage) (**Submit new → MCP connector**). Requirements: [submission guide](https://claude.com/docs/connectors/building/submission), [review criteria](https://claude.com/docs/connectors/building/review-criteria).

## Before submitting

- [x] Every tool has a title and a read-only or destructive hint
- [x] Privacy policy at `/privacy`
- [x] Icon, listing text and example prompts
- [x] Narrow GitHub access: users choose the repositories (GitHub App)
- [x] Limits per user
- [x] No pages or GitHub tokens on disk
- [x] GitHub App owned by an organization (`agentgarden`), public
- [x] Open sign-in to everyone
- [x] Support contact: `support@pustaka.wiki`
- [x] Every tool run from Claude since the proxy change
- [ ] Confirm that using the GitHub API is accepted: `mcp-review@anthropic.com`
- [x] Submitted for review (2026-12-29)
- [x] Approved and published (2026-12-30)

## Listing

| Field | Value |
| --- | --- |
| Server URL | `https://pustaka.wiki/mcp` |
| Name | Pustaka |
| Slug (permanent) | `pustaka` |
| One-liner | Turn scattered documents into a small, cited wiki that Claude reads first and keeps up to date. |
| Documentation | https://github.com/agentgarden/pustaka/blob/main/docs/cloud.md |
| Privacy policy | https://pustaka.wiki/privacy |
| Support contact | support@pustaka.wiki |
| Icon | [icon.png](icon.png), [icon.svg](icon.svg) |

**Description**

> Pustaka gives Claude a knowledge base it builds and maintains for you. Claude reads each document once, with a connector such as Google Drive, and saves a short summary that links back to the original. It then combines the summaries into pages about your topics and decisions.
>
> Next time you ask, Claude reads those pages first and cites them, instead of searching and re-reading every document. When a document changes, the pages that rely on it are marked stale until they are rewritten. Outdated documents can be archived with a reason, so the history stays searchable.
>
> Each knowledge base is plain Markdown in a GitHub repository you own. Pustaka is a go-between: it stores neither your pages nor your GitHub tokens. Every change is a commit made as you, and your GitHub permissions decide who can read or edit. It runs no AI model and is open source.

## Use cases and example prompts

1. **Build:** "Set up my repo you/harbor-kb as a Pustaka knowledge base, then ingest the documents in this Drive folder, 10 at a time."
2. **Ask:** "Using Pustaka harbor-kb, what did we decide about Saturday opening hours? Cite the pages."
3. **Maintain:** "Check harbor-kb's sources against the Drive folder: what is new, changed or missing?"

**Needed before connecting:** a GitHub account and an empty private repository. The Google Drive connector, if the documents are in Drive.
**Reads or writes:** both.

## Sign-in and data

- **Authentication:** OAuth 2.0, always required. Clients register themselves (dynamic client registration).
- **API:** Pustaka's own service, which reads and commits knowledge bases through GitHub's public API with the user's permission. It stores no pages or GitHub tokens. GitHub is a third party.
- **Health data, sponsored content, payments, AI media generation:** none.

## Portal steps, ready to paste

| Step | Answer |
| --- | --- |
| Connection | `https://pustaka.wiki/mcp`, one URL for everyone |
| Tools | synced from the server: 5 read-only, 4 that write |
| Categories | Productivity, Knowledge management (pick the closest offered) |
| Company | Agent Garden, https://pustaka.wiki |
| Authentication | Required, OAuth with dynamic client registration |
| Underlying API | a third party's API (GitHub), used with each user's own permission |
| Test & launch | confirm only after every tool above is ticked |
| Allowed link URIs | none, the connector opens no links itself |

If a reviewer asks for test access: any GitHub account works. Prepare a repo with sample pages first.
