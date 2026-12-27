# lmsgrab

Download course files from NUST LMS or another Moodle site.
Run `lms download` once, then use `lms new` to get only the changes.

## Install

Use Python 3.8 or later. The Windows installer can install Python for you.
The installer also connects supported AI apps to LMS for your user account.
These connections work across projects and include assignment submission.

**macOS or Linux**

```sh
curl -fsSL https://raw.githubusercontent.com/HaseebUllahButt/lmsgrab/main/install.sh | sh
```

**Windows PowerShell**

```powershell
irm https://raw.githubusercontent.com/HaseebUllahButt/lmsgrab/main/install.ps1 | iex
```

## Download your first course

Open a new terminal. Skip `lms login` if you signed in during setup.
The login command exchanges your password for an access key and stores only the key for authentication.

```sh
lms login
lms courses
lms download --course 1857
```

Replace `1857` with a course ID from the list. Look in `Downloads/LMS` for lectures, labs, assignments and other material.
The tool numbers lectures by upload date and can reuse local files from Downloads, Desktop and Documents.

| Task | Command |
| --- | --- |
| Download all courses | `lms download` |
| Include textbooks | `lms download --books` |
| Skip textbooks without a prompt | `lms download --no-books` |
| Make an archive too | `lms download --zip` |
| Fetch fresh copies | `lms download --force` |

## Update

```sh
lms update
```

Your login, download history and files stay as they are.

**If your old version does not know `lms update`,** run the [install command](#install) once.
It updates the old version in place. If you use NUST LMS, it then asks you to sign in once more,
because NUST moved LMS sign-in to AMS.

## Submit an assignment

Replace the course ID, assignment and file name in this example.

```sh
lms submit 1854 "Assignment 01" myfile.pdf
```

This saves a draft. **Add `--final` only when you want to submit for grading.**

## Use an AI app

Restart the app after installation. Accept the LMS server prompt if you trust the connection.
Start a chat and ask “What's new in Algorithms?”

When the LMS sign-in ends, the app signs in again with your saved details.
If AMS wants a picture check, the app shows you the picture and asks for its 6 characters.

Run `lms start` to choose an app, sign in and open it.
Use `lms setup-agent` to connect apps without opening one.

<details>
<summary>Supported apps and guided setup</summary>

The installer automatically registers the **LMS MCP server for your user account**
in **Claude Code, Codex (CLI and VS Code extension), OpenCode, Cursor, Antigravity,
and GitHub Copilot (CLI and VS Code)**. It also connects detected Claude Desktop,
Gemini CLI and Windsurf installs. These settings apply across projects, including
when an editor's separate CLI isn't installed. You do not need to run `lms start`
before every chat or configure each repository.

The model receives descriptions of the LMS tools: checking your login, listing
courses, downloading lectures and new material, and submitting assignments.
The app starts the local server on demand; no background service or public port
is needed. Registration is per app and per OS user, not a universal OS registry.

On an interactive install, it also offers the existing guided setup:

1. **Pick your AI apps.** It lists the ones on your computer (Claude Code,
   Codex, OpenCode, Claude Desktop, Gemini CLI, Cursor, Antigravity, Copilot, Windsurf). All are
   picked; press Enter, or type just the numbers you want.
2. **Log in.** Your LMS username and password, same as the website.
3. **Pick one to open.** Claude Code, Codex and OpenCode come first. It opens
   already knowing what to do: it lists your courses and asks what you want.

You can run these steps again any time with `lms start`.

</details>

<details>
<summary>Folder layout and failed downloads</summary>

```
LMS/
  CS-417 Large Language Model/
    Lectures/            lecture slides, notes, books
    Labs/                lab manuals and notebooks
    Assignments/         assignment files
    Course Material/     outline, textbooks, references
  CS-251 Design & Analysis of Algorithms/
    ...
```

`--zip` also packs the whole thing into one `LMS.zip`.
You can add it when your files are already downloaded, too.

Downloads report how many files were downloaded, reused, already in place,
or failed. If any fail, the command exits with an error and lists the failures.
Run the same command again to retry; failed updates are not marked as downloaded.
`--force` bypasses local copies and the download history, including with `lms new`.

</details>

<details>
<summary>Updates, settings and repairs</summary>

`lms update` runs the installer above again. It updates both the command and the
global AI integrations. Updates keep your saved login, download history, downloaded lectures and unrelated AI app settings.
They refresh the command and MCP registrations, then finish without repeating
the app-selection wizard. Restart your AI apps afterward.

Both installers download and check the new code before replacing the old copy.
If the replacement fails its startup check, the old code is restored. A failed
download leaves the installation alone. If an AI settings file needs repair,
the installer reports it without resetting that file; fix it and rerun the command.

On Linux/macOS, it adds `~/.local/bin` to new bash, zsh, sh and fish terminals.
On Windows, it adds the command folder to your user PATH. Already-open terminals
and editors must be fully restarted to pick up PATH changes. Windows and WSL
are separate environments: install in the one where your agent runs.

MCP entries use the absolute Python and server paths, so editors do not need to
find `lms` on PATH. Existing unrelated settings and servers are kept; modified
settings get a `.lms-backup` copy. JSONC settings are accepted and written back as
JSON, with the original comments retained in that backup. Invalid settings are
reported and left untouched. `lms setup-agent` can be rerun after installing a new
app or creating an editor profile; `--all` includes every supported integration.

For noninteractive installs, set `LMSGRAB_NO_START=1` (PowerShell:
`$env:LMSGRAB_NO_START='1'`). Registration still runs; login and app launch are skipped.

Configuration formats follow the official documentation for
[Claude Code](https://code.claude.com/docs/en/mcp),
[Codex](https://developers.openai.com/learn/docs-mcp),
[OpenCode v1](https://opencode.ai/docs/mcp-servers/) and
[v2](https://dev.opencode.ai/v2/docs/mcp-servers/),
[Cursor](https://cursor.com/docs/mcp),
[Antigravity](https://www.antigravity.google/docs/mcp), and
[Copilot / VS Code](https://code.visualstudio.com/docs/agent-customization/mcp-servers).

</details>
