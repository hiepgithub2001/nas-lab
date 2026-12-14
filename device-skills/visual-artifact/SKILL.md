---
name: visual-artifact
description: Make a visual explanation with the visual-explainer skill and publish it as a private claude.ai artifact, so it opens from a link on any device. Use when the user asks for a visual, diagram, explainer, recap, comparison or review "as an artifact", "as a link", "to open on my phone" or "to share", or asks to publish or update a page visual-explainer made. For a page that only needs to open on this machine, use visual-explainer alone.
---

# Publish a visual explanation as an artifact

`visual-explainer` designs and renders the page. This skill adds the step it
lacks: making that page work on claude.ai, and publishing it.

An editable document, dashboard, slide deck, spreadsheet or whiteboard is not
this skill's job: call the artifacts server's `guide` with `intent` and use the
type it names.

## Step 1: make the page

Invoke `visual-explainer:visual-explainer` and follow it. Read the real code or
data first; every number on the page needs a source. Write
`~/.agents/diagrams/<name>.src.html` with two additions:

- `<title>` in two to four words: it becomes the artifact's name.
- Right after it, `<meta name="claude:search" content="…">`: two to four plain
  sentences (40-600 characters) on what the page shows and how it looks.

It is going on the internet, so leave out addresses, host names, logins, home
paths and people's names. Say "the NAS", not its IP.

Render it, fix every `✗`, and look at the sheet once:

```bash
K=$(ls -d ~/.claude/plugins/cache/visual-explainer-marketplace/visual-explainer/*/ | sort -V | tail -1)
node "${K%/}/kit/render.mjs" ~/.agents/diagrams/<name>.src.html
```

**"Visual check skipped: playwright-core is not installed"** comes back after
each plugin update. Do not run the command it prints: that installs a version
needing Node 20, which then breaks the render on this machine's Node 18. Use:

```bash
npm install --no-save --ignore-scripts --prefix "${K%/}" playwright-core@1.57.0
```

## Step 2: prepare it for claude.ai

From the root of the project the page is about, so it can compare the page with
the secrets in that project's `.env`, if there is one:

```bash
python3 ~/.claude/skills/visual-artifact/scripts/prepare.py ~/.agents/diagrams/<name>.html
```

It makes the page follow the viewer's light/dark setting on claude.ai and writes
`<name>.artifact.html`. It refuses a page that loads something artifacts block
or that holds private details. Fix the `.src.html` and render again. Never edit
the output, and never publish a page it refused. If a `✗` is a false match,
reword the page. Read each `!` line and decide whether it matters.

The check knows patterns, not meaning: read the page yourself for anything
private that has no pattern, such as a person's name.

## Step 3: publish

Load the tools if needed: `ToolSearch` with
`select:mcp__claude-artifacts__publish_files,mcp__claude-artifacts__get_artifact,mcp__claude-artifacts__list_files`.
Read the server's `guide` topic `pages` once per session.

**New page:** `publish_files` with `files: [{as: "index.html", path: "<absolute
path>/<name>.artifact.html"}]`, the `title`, and a one-word `icon`.

**Update:** when the user changes a page that was already published, keep its
link. Find it with `list_artifacts` (`query`: the title), take `version` and
`read` from `get_artifact`, and pass `slug`, `base_version`, and `shared_live`
when `read` is not `owner`. Anyone it is shared with sees the change at once, so
if it is shared, say so first. Never make a second artifact of the same page.

If publishing is refused, report why. Do not look for another host.

## Step 4: hand over

One sentence on what the page shows, then the link. Say that it is private until
the user shares it from the page's own Share menu, which Claude cannot do for
them. Mention the source path, for later changes.
