# My AI Skills

My personal compilation of AI agent skills: the collections I use every day, plus four skills of my own.
One command installs all of it into the AI coding harness you use.

It works in **Claude Code, Codex, Antigravity, Hermes Agent, DeepSeek Harness, Gemini CLI** and 70+ other harnesses,
because they all read the same open `SKILL.md` skill format.

> **This is a compilation.** Apart from the four skills in [My skills](#my-skills), every skill here is the
> work of its original authors. Nothing of theirs is copied into this repo: the installer downloads each
> collection directly from its author's repository. See [Credits](#credits).

## My skills

| Skill | What it does |
|---|---|
| [`swarm`](skills/swarm/SKILL.md) | Antigravity-style swarm for any harness. A coordinator splits a task, runs parallel workers in isolated git worktrees, keeps them in sync on a shared append-only message board, merges their work, and runs adversarial verifiers before calling it done. Includes a members roster (`swarm.sh status`) and a self-test. |
| [`skill_select`](skills/skill_select/SKILL.md) | A router for large skill libraries: a 4-step method plus a categorized catalog of 768 skills, so the agent picks the right skill (or chain of skills) for a task. |
| [`prompt_improvement`](skills/prompt_improvement/SKILL.md) | Turns a rough prompt into a precise one, picks the skills to use via `skill_select`, and always asks you to confirm before it acts. |
| [`codemap`](skills/codemap/SKILL.md) | An interactive, plain-English map of a codebase: features, files, functions, calls, flows, issues, and what changed in git. It refreshes itself after each agent turn without using AI; the AI only adds short notes. It also writes `codemap/CODEMAP.md`, so agents can find the right files without reading the whole repo. |

## Install

You need **Node.js 18+**, **git** and **bash** (Linux, macOS, or Windows via WSL).

```bash
git clone https://github.com/MSpider3/my-ai-skills.git
cd my-ai-skills

./install.sh                                          # everything, into Claude Code
./install.sh codex antigravity hermes-agent deepseek  # everything, into several harnesses at once
./install.sh --mine claude-code                       # only my four skills
```

Only want my four skills and don't want to clone? This works too:

```bash
npx skills add MSpider3/my-ai-skills -g -a claude-code   # or -a codex, -a hermes-agent, ...
```

Restart your harness afterwards so it loads the new skills.

### Or let your AI agent install it

Don't want to do it by hand? Paste this into your AI agent (Claude Code, Codex, Antigravity, Hermes, …)
and it will do the install for you:

```text
Install the AI skills collection from https://github.com/MSpider3/my-ai-skills for this harness.
Clone the repo, read its README, then run ./install.sh with the harness name that matches you
(for example: ./install.sh claude-code). If you want only the author's own four skills, use --mine.
When it finishes, tell me what was installed, what was skipped, and anything that failed.
```

Your agent will ask before running commands if your harness is set up that way, so you stay in control.

| Harness | Name to pass | Where the skills go |
|---|---|---|
| Claude Code | `claude-code` | `~/.claude/skills` |
| Codex | `codex` | `~/.agents/skills` |
| Antigravity | `antigravity` / `antigravity-cli` | `~/.gemini/config/skills` |
| Hermes Agent | `hermes-agent` | `~/.hermes/skills` |
| DeepSeek Harness | `deepseek` | `~/.dsh/skills` (linked from `~/.agents/skills`) |
| Gemini CLI | `gemini-cli` | `~/.gemini/skills` |
| Others | any agent id that [`npx skills`](https://github.com/vercel-labs/skills) supports | that harness's skill folder |

### Good to know

- **It's big.** The full install is about 670 skills. Use `--mine` if you only want my four.
- **The full install also runs two other installers.** GSD's own installer runs for every harness it supports (all except DeepSeek Harness). If you install for `codex` and have the `codex` command, it also adds OpenAI's Codex Security plugin with `codex plugin add`.
- **Skills run with your agent's permissions.** Some of them install software or run setup scripts when you use them. Read a skill before you rely on it.
- **No telemetry.** The installer turns off the `npx skills` install telemetry.
- **Update everything:** `npx skills update -g`. **Remove a skill:** `npx skills remove <name> -g`.
- **`swarm` needs** `git`, `bash` and `flock` (built into Linux; on macOS run `brew install flock`).
- **`codemap` needs** `git`, Python 3 and [graphify](https://pypi.org/project/graphifyy/) (`uv tool install graphifyy`).
- **`skill_select`'s catalog** links to where Claude Code keeps each skill. Other harnesses still work, because the agent picks skills by name.

## Credits

Everything below belongs to its authors, under its own license. `install.sh` downloads it straight from them.

| Collection | Author / source | Skills | License |
|---|---|---|---|
| Hermes Agent skills | [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent) | ~186 | MIT |
| Everything Claude Code (ECC) | [affaan-m/ECC](https://github.com/affaan-m/ECC) | ~330 | MIT |
| Agent Skills | [addyosmani/agent-skills](https://github.com/addyosmani/agent-skills) | ~26 | MIT |
| Ponytail | [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) | 6 | MIT |
| Ralph | [snarktank/ralph](https://github.com/snarktank/ralph) | 2 | MIT |
| Skills CLI skills (find-skills, …) | [vercel-labs/skills](https://github.com/vercel-labs/skills) | 3 | MIT |
| HyperFrames | [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes) | ~16 | see repo |
| OpenAI skills (skill-creator, skill-installer, openai-docs, imagegen, …) | [openai/skills](https://github.com/openai/skills) | ~43 | see repo |
| GSD (get-shit-done), via its own installer | [open-gsd/gsd-core](https://github.com/open-gsd/gsd-core) | ~71 | MIT |
| Codex Security (threat-model, deep-security-scan, …), Codex only | [openai/codex-security](https://github.com/openai/codex-security) | 15 | Proprietary (OpenAI) |

These come with a harness or another tool, so `install.sh` doesn't install them:

| Collection | Source | How to get it |
|---|---|---|
| Antigravity built-ins (agy-customizations, antigravity-guide, …) | Google Antigravity | Included with Antigravity. |
| reverse-engineer-anything | [morluto/rea](https://github.com/morluto/rea) | Comes with REA. |

`skill_select`'s catalog also lists a few skills I picked up whose original source I haven't confirmed
(graphify, karpathy-guidelines, review-agent, technical-project-management). If one is yours, open an
issue and I'll credit you and link it.

## Checks

`bash test_install.sh` tests the installer offline, using fake commands, so nothing gets installed.
`bash skills/swarm/test_swarm.sh` tests the swarm board and worktree helper.
`python3 -m unittest discover -s skills/codemap/tests` tests codemap (run it with graphify's Python).

## License

My four skills (`skills/swarm`, `skills/skill_select`, `skills/prompt_improvement`, `skills/codemap`) and `install.sh` are
MIT-licensed, see [LICENSE](LICENSE). Everything the installer downloads stays under its authors' licenses.
