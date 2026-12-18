"""Prompts, confirmations and output, following clig.dev.

- Prompts appear only when stdin and stderr are terminals and --no-input wasn't
  passed. They render on stderr, so stdout stays clean for results and --json.
- Without a terminal, missing input fails with exit 2 and names the flag to pass.
- Confirmations are graded by severity: mild (none), moderate (y/N, or --yes),
  severe (type a word, or --yes).
"""

import json
import os
import sys


class Options:
    json = False
    no_input = False
    yes = False
    dry_run = False
    verbose = False
    color = True


opts = Options()

# Set when a confirmation was given at a prompt, so the menu can print an
# equivalent command that includes --yes.
confirmed = False

# Set once a command has printed its result, so an error raised afterwards
# doesn't print a second JSON document on stdout.
emitted = False


class Q6Error(Exception):
    exit_code = 1


class Failure(Q6Error):
    """The action ran and failed, or the TV is in a state it can't act on."""


class UsageError(Q6Error):
    """Bad or missing input. Exit 2, like argparse."""

    exit_code = 2


class Cancelled(Q6Error):
    """The user declined a confirmation."""


# --- output ------------------------------------------------------------------

def _use_color(stream):
    if not opts.color or os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    return stream.isatty()


def style(text, code, stream=None):
    stream = stream or sys.stdout
    return f"\033[{code}m{text}\033[0m" if _use_color(stream) else text


def bold(text, stream=None):
    return style(text, "1", stream)


def red(text, stream=None):
    return style(text, "31", stream)


def green(text, stream=None):
    return style(text, "32", stream)


def yellow(text, stream=None):
    return style(text, "33", stream)


def dim(text, stream=None):
    return style(text, "2", stream)


def info(message):
    """Progress and notes: stderr, never stdout."""
    print(message, file=sys.stderr, flush=True)


def warn(message):
    print(yellow(f"warning: {message}", sys.stderr), file=sys.stderr, flush=True)


def debug(message):
    if opts.verbose:
        print(dim(message, sys.stderr), file=sys.stderr, flush=True)


def preview(text):
    """Show what's about to change, when a prompt will ask about it. With --yes
    or without a terminal the result says the same, so stay quiet."""
    if interactive() and not opts.yes:
        info(text)


def emit(data, text):
    """Print a command's result: JSON with --json, else the human text."""
    global emitted
    emitted = True
    if opts.json:
        print(json.dumps(data, indent=2, default=str))
    elif text:
        print(text)


def table(rows, headers):
    """Plain aligned columns. rows: list of tuples of str."""
    rows = [[str(c) for c in r] for r in rows]
    widths = [len(h) for h in headers]
    for r in rows:
        widths = [max(w, len(c)) for w, c in zip(widths, r)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join(lines)


# --- prompts -----------------------------------------------------------------

BACK = object()
QUIT = object()


def interactive():
    if opts.no_input:
        return False
    return sys.stdin.isatty() and sys.stderr.isatty()


def _output():
    from prompt_toolkit.output import create_output

    return create_output(stdout=sys.stderr)


def _ask(question):
    """unsafe_ask: let Ctrl-C raise KeyboardInterrupt (exit 130) instead of
    questionary's default of returning None."""
    return question.unsafe_ask()


def _need_terminal(what, flag):
    raise UsageError(f"{what} is required. Pass {flag}" + (
        "." if opts.no_input else ", or run in a terminal to be asked."))


def select(message, choices, flag, what=None, navigation=False, default=None):
    """choices: list of (title, value). navigation adds Esc/Left = back and
    q = quit, for the menu."""
    import questionary
    from prompt_toolkit.keys import Keys

    if not interactive():
        _need_terminal(what or message, flag)
    q = questionary.select(
        message,
        choices=[questionary.Choice(t, value=v) for t, v in choices],
        default=default,
        output=_output(),
        instruction="(arrows, Enter" + (", Esc back, q quit)" if navigation else ")"),
    )
    if navigation:
        kb = q.application.key_bindings
        kb.add(Keys.Escape, eager=True)(lambda e: e.app.exit(result=BACK))
        kb.add(Keys.Left, eager=True)(lambda e: e.app.exit(result=BACK))
        kb.add("q", eager=True)(lambda e: e.app.exit(result=QUIT))
    return _ask(q)


def checkbox(message, choices, flag, what=None, checked=None):
    """choices: list of (title, value). Returns the chosen values (may be empty)."""
    import questionary

    if not interactive():
        _need_terminal(what or message, flag)
    checked = set(checked or [])
    return _ask(questionary.checkbox(
        message,
        choices=[questionary.Choice(t, value=v, checked=v in checked) for t, v in choices],
        output=_output(),
    )) or []


def text(message, flag, what=None, default=""):
    import questionary

    if not interactive():
        _need_terminal(what or message, flag)
    return _ask(questionary.text(message, default=default, output=_output())).strip()


def secret(message, flag, what=None):
    import questionary

    if not interactive():
        _need_terminal(what or message, flag)
    return _ask(questionary.password(message, output=_output())).strip()


def pause():
    import questionary

    if interactive():
        _ask(questionary.press_any_key_to_continue(output=_output()))


def confirm(summary, level="moderate", word=None):
    """Ask before a change. mild: never asks. moderate: y/N. severe: type `word`.

    --yes skips the question. Without a terminal, a moderate or severe change
    needs --yes (exit 2). Declining raises Cancelled (exit 1)."""
    global confirmed
    import questionary

    if level == "mild" or opts.yes:
        return
    if not interactive():
        raise UsageError("This changes the TV, so it needs confirmation. Pass --yes to go "
                         "ahead, or --dry-run to see what would change.")
    if level == "severe":
        answer = _ask(questionary.text(
            f"{summary}\n  Type '{word}' to go ahead (anything else cancels):",
            output=_output()))
        ok = (answer or "").strip() == word
    else:
        ok = _ask(questionary.confirm(summary, default=False, output=_output()))
    if not ok:
        raise Cancelled("Cancelled, nothing changed.")
    confirmed = True
