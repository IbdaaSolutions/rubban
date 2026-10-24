# Example: one product, several repositories

Rubban grew out of a common setup. One product is split across several repositories that sit in
one folder, and one Claude Code session per repository runs beside its own virtualenv and dev
server. When a change spans repositories, prompts and replies get copied between sessions by
hand. This page walks through that setup with invented names and placeholder paths.

## The folder

```text
/path/to/product/                 # itself a git repo: handover notes, shared docs, a logo
├── CLAUDE.md                     # "route work to the right repository"
├── handover.md
├── Logo/
├── product-app/                  # git repo: API, web front end and mobile app
│   ├── CLAUDE.md, AGENTS.md, .claude/, .specify/
│   ├── backend/CLAUDE.md         # module rules, read by product-app's own session
│   └── frontend/CLAUDE.md
├── product-site/                 # git repo: marketing site and billing
├── product-infra/                # git repo: infrastructure as code
└── product-studio/               # git repo: design work
```

Members may also live elsewhere on disk. Add them with "Add a member folder from elsewhere on
disk?" during `rub init`, or later with `rub member add`.

## Choosing members

```text
$ rub init /path/to/product
Candidate folders under /path/to/product:
  1. .  [git repository, CLAUDE.md, Claude settings]
  2. product-app  [git repository, CLAUDE.md, AGENTS.md, Claude settings, spec-kit]
  3. product-infra  [git repository, CLAUDE.md, AGENTS.md, Claude settings, spec-kit]
  4. product-site  [git repository, CLAUDE.md, AGENTS.md, Claude settings, spec-kit]
  5. product-studio  [git repository, CLAUDE.md, AGENTS.md, Claude settings, spec-kit]
  (2 folders inside these repositories are not listed: their sessions load those folders' files themselves. Use --all to list them.)
```

Pick the four repositories (2–5). `backend/` and `frontend/` are modules of `product-app`:
its session reads their `CLAUDE.md` when it works in them, so they don't need sessions of their
own.

Usually leave the root (1) out. The lead session already plays the "route work across
repositories" role that the root's `CLAUDE.md` describes. If you do make the root a member, its
session also reads nested members' `CLAUDE.md` files whenever it touches files inside them.
That's Claude Code behaviour (documented by Claude Code; not measured by Rubban: INFERRED), and
`rub init` warns about it.

## Inherited instructions

Claude Code also loads `CLAUDE.md` files from **parent** folders (MEASURED: research E1). So a
session started in `product-app/` would also read `/path/to/product/CLAUDE.md`. For each member, `rub init` lists
every such file with where it comes from and what it does. Two effects to watch for:

- **A parent CLAUDE.md hides the member's AGENTS.md.** When any CLAUDE.md loads, a member that
  has only an `AGENTS.md` is no longer read from that file. Exclude the parent file to keep the
  member's own rules in charge (MEASURED: research E2).
- **User-level files:** `~/.claude/CLAUDE.md` is listed and can be excluded (MEASURED: research
  E23). User-level `~/.claude/rules/*.md` are listed but not offered for exclusion, since that
  was not measured (GUESSED).

Every listed file is excluded at launch unless you tick it. Rubban excludes files through
settings it passes when it starts the session, and never edits the member.

## The resulting config

`rub init` writes `<config>/workspaces/product.toml`, outside every repository:

```toml
schema = 1
name = "product"
root = "/path/to/product"

[lead]
enabled = true

[[members]]
name = "product-app"
path = "/path/to/product/product-app"
role = "The product itself: API, web front end and mobile app."
inherit = []
detected = ["git", "claude_md", "agents_md", "claude_dir", "specify"]

  [[members.start_commands]]
  name = "api"
  command = "source .venv/bin/activate && make run"

[[members]]
name = "product-site"
path = "/path/to/product/product-site"
role = "Marketing site, CMS and billing."
inherit = []
detected = ["git", "claude_md", "agents_md", "claude_dir", "specify"]

[[members]]
name = "product-infra"
path = "/path/to/product/product-infra"
role = "Infrastructure: plan and lint freely, never apply."
inherit = []
detected = ["git", "claude_md", "agents_md", "claude_dir", "specify"]
```

## Projects, conversations and the brief

The same file can carry the 002 settings (all keys are in
[examples/workspace.example.toml](../examples/workspace.example.toml)):

```toml
[history]
max_age_days = 365      # how long the board keeps each conversation's record
max_messages = 2000     # per conversation

[board]
start_conversations = true   # false: start, resume and branch only from the CLI

[[presets]]               # a saved start; shown in full before use, never a permission setting
name = "review"
mode = "plan"
brief = true

[[members]]
name = "product-app"
# ...
brief = true              # this member's new conversations get the project brief
worktrees = false         # true: conversations may run in separate copies Claude Code creates
                          # under product-app/.claude/worktrees/ (you must opt in per member)
```

With `product` running, a second workspace (say `side-project`) can run beside it under the same
service; each shows on Home. If you want to group them, put them in a space
([examples/spaces.example.toml](../examples/spaces.example.toml)):

```bash
rub space add client-work --title "Client work"
rub space move product client-work
rub project list
```

A typical day, with placeholder ids:

```bash
rub conv new product-app                      # a new conversation
rub conv new --lead --plan --with product-app --with product-site   # plan across two members
rub conv list --member product-app            # history, newest first
rub conv resume 0199ab12                      # a unique id prefix of 8+ characters is enough
rub conv search "pricing page"                # titles and Rubban's records only
rub brief edit                                # opens $EDITOR; each save is a new revision
rub member set product-app --brief on
```

Plan documents appear on the board for the lead's plans only (Claude Code resolves
`plansDirectory` inside the project root, and a member's root is not Rubban's; MEASURED, 2.1.304,
2026-10-20). `product-app`'s own plan conversation shows its plan through final replies. Turning
`worktrees` on for a member is your opt-in: Claude Code creates the copy, the repository then
shows an untracked `.claude/` folder, and Rubban never deletes the copy.

Remote Control is off by default and is chosen per project, member and conversation. To turn it on
for a project: `rub project set --remote-control on` (new launches only).

## The lead's folder, archiving and removing

By default the lead runs in a Rubban-owned folder. To run it in a folder you choose (here the
product root, whose `CLAUDE.md` already routes work), set it in the file or with
`rub lead folder /path/to/product`; Rubban warns that the lead may load its members' instruction
files and that the product-app folder would be shared if it were a member. The roster reaches the
lead in its appended prompt, and nothing is written into that folder.

```toml
[lead]
enabled = true
folder = "/path/to/product"     # unset: Rubban's own folder
```

A stopped agent can be archived (`rub member archive product-studio`, restore with `rub member
restore`) or removed (`rub member rm`); removing keeps its records labelled "removed" unless you
add `--clear-records`. `rub project archive|restore|rm` do the same for a whole project, and
`rub doctor` shows whether each folder has been used by Claude Code before.

## Running it

```bash
rub up                    # the board only; prints a setup link if no owner account exists yet
rub up -w product         # one session per member + side windows + the lead, for this project
rub status                # each session's lane, with where that state came from and its age
rub attach product-app    # the real session; detach with the usual tmux keys
rub down -w product       # stops this project; the board keeps running
rub down --all            # stops every project and the board; never touches anything else
```

Ask the lead something like "ask product-app and product-site what they need to change for the
new pricing page, then summarise". The lead messages each member session with Claude Code's
built-in cross-session messaging. Each member answers from inside its own repository, under its
own rules and permissions. On the board each member's conversation shows its state and its
final replies, and marks a turn started by a message from another session rather than by you.
