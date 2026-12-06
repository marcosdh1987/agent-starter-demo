# Third-party notices

This repository's own code and documentation are released under the MIT
License in [`LICENSE`](LICENSE). It also redistributes a small amount of
third-party material and depends on third-party packages, which keep their own
terms. This file records what, from where, and under which terms. `skills-lock.json` is the machine-readable record for the vendored
skills (source, licence and content hash per skill).

## Vendored development skills

The directories under `.github/skills-external/` are copies of skills written by
other people. They are instructions for AI coding assistants, used while
*developing* this repository; none of them ships in the Python wheel or runs
inside the agent. `make sync-skills` projects the same files, unmodified, into
`.claude/skills/`, `.opencode/skills/`, `.codex/skills/` and `.agents/skills/`,
so the notices below cover those copies too.

| Skill directory | Upstream | Licence | Copyright |
|---|---|---|---|
| `brainstorming`, `executing-plans`, `finishing-a-development-branch`, `requesting-code-review`, `subagent-driven-development`, `test-driven-development`, `using-git-worktrees`, `writing-plans` | <https://github.com/obra/superpowers> | MIT | Copyright (c) 2025 Jesse Vincent |
| `langchain-architecture` | <https://github.com/wshobson/agents> | MIT | Copyright (c) 2024 Seth Hobson |
| `ui-ux-pro-max` | <https://github.com/nextlevelbuilder/ui-ux-pro-max-skill> | MIT | Copyright (c) 2024 Next Level Builder |
| `writing-clearly-and-concisely` | <https://github.com/obra/the-elements-of-style> | Public domain | Includes the text of William Strunk Jr., *The Elements of Style* (1918), which is in the public domain |
| `source-command-retro`, `source-command-verify` | first-party (recorded as such in `skills-lock.json`) | MIT, as this repository | Copyright (c) 2026 Marcos Esteban Soto |

The MIT-licensed skills above are redistributed under the following terms. The
copyright line for each is the one in the table.

```
MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

To stop redistributing them altogether, run `make purge-external-skills` and
then `make sync-skills`. The operating playbook in the adapter files
(`CLAUDE.md`, `AGENTS.md`, `OPENCODE.md`) names a few of them and would need the
matching edit.

## Python dependencies

Dependencies are installed from PyPI at build time and are **not** vendored in
this repository; `uv.lock` pins the exact versions. A survey of the locked
environment (177 distributions, runtime and development) on 2026-12-06 found:

- MIT, BSD (2- and 3-clause), Apache-2.0, ISC and PSF-2.0 for all but four
  packages;
- MPL-2.0 (file-level copyleft, compatible with use as an unmodified
  dependency) for `certifi`, `pathspec`, and in part `orjson` and `tqdm`;
- no GPL, LGPL, AGPL or source-available (SSPL, BUSL) licences.

Anyone who redistributes a built artefact (a Docker image, a bundled
application) redistributes those packages and takes on their notice
requirements; regenerate the survey from the environment you actually ship.

## Services and tools referenced but not included

These are downloaded or contacted only when you opt in, under their own terms:
Chromium via Playwright (`make browser-install`), Open WebUI
(`docker-compose.yml` pulls `ghcr.io/open-webui/open-webui`), LangGraph Studio
(`make studio`), Langfuse, the MCP servers named in `.mcp.json`, and whichever
model provider you configure. Content returned by the Wikipedia example tool is
licensed by Wikipedia's contributors under CC BY-SA.
