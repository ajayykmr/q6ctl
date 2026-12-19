"""Prompts, confirmations and output, following clig.dev.

- Prompts appear only when stdin and stderr are terminals and --no-input wasn't
  passed. They render on stderr, so stdout stays clean for results and --json.
- Without a terminal, missing input fails with exit 2 and names the flag to pass.
- Confirmations are graded by severity: mild (none), moderate (y/N, or --yes),
  severe (type a word, or --yes).
- The menu (menu.py) sets `sink` and `frontend` below, so the same command
  code shows its output and asks its questions inside the menu's screens.
"""

import json
import os
import sys
import threading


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

# Set when the last command ended because the user declined or cancelled.
cancelled = False

# Set by the menu when Esc is pressed while a command waits for the TV.
stop = threading.Event()


def pause(seconds):
    """Sleep while waiting for the TV; stops the command if the menu's Esc asks."""
    if stop.wait(seconds):
        raise Cancelled("Stopped waiting, nothing changed.")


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

# Set by the menu to show output in its own window: called as sink(text, kind),
# kind being "info", "warn", "debug", "error" or "result".
sink = None


def write(text, kind="info"):
    """Results go to stdout, everything else to stderr; or all to the sink."""
    if sink is not None:
        sink(text, kind)
    else:
        print(text, file=sys.stdout if kind == "result" else sys.stderr, flush=True)


def _use_color(stream):
    if sink is not None:  # the menu styles lines itself
        return False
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
    write(message)


def warn(message):
    write(yellow(f"warning: {message}", sys.stderr), "warn")


def debug(message):
    if opts.verbose:
        write(dim(message, sys.stderr), "debug")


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
        write(json.dumps(data, indent=2, default=str), "result")
    elif text:
        write(text, "result")


def table(rows, headers):
    """Plain aligned columns under uppercase headings (as kubectl and docker
    print them), readable without color. rows: list of tuples of str."""
    headers = [h.upper() for h in headers]
    rows = [[str(c) for c in r] for r in rows]
    widths = [len(h) for h in headers]
    for r in rows:
        widths = [max(w, len(c)) for w, c in zip(widths, r)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(headers, widths)).rstrip()]
    lines += ["  ".join(c.ljust(w) for c, w in zip(r, widths)).rstrip() for r in rows]
    return "\n".join(lines)


# --- prompts -----------------------------------------------------------------

# Set by the menu to ask in its own dialogs instead of questionary's inline
# prompts. An object with select, checkbox, text, secret and confirm methods
# (see the functions below); each returns None when the user cancels.
frontend = None


def interactive():
    if opts.no_input:
        return False
    if frontend is not None:
        return True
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


def _answered(answer):
    """A dialog the user closed with Esc cancels the whole command."""
    if answer is None:
        raise Cancelled("Cancelled, nothing changed.")
    return answer


def select(message, choices, flag, what=None, default=None):
    """choices: list of (title, value). Returns the chosen value."""
    if not interactive():
        _need_terminal(what or message, flag)
    if frontend is not None:
        return _answered(frontend.select(message, choices, default))
    import questionary
    from prompt_toolkit.styles import Style

    return _ask(questionary.select(
        message,
        choices=[questionary.Choice(t, value=v) for t, v in choices],
        default=default,
        output=_output(),
        # questionary keeps the default choice in reverse video ("selected")
        # after the pointer moves away, so two items looked current. The
        # pointer alone marks the current item.
        style=Style([("selected", "noreverse"), ("pointer", "bold")]),
    ))


def checkbox(message, choices, flag, what=None, checked=None):
    """choices: list of (title, value). Returns the chosen values (may be empty)."""
    if not interactive():
        _need_terminal(what or message, flag)
    checked = set(checked or [])
    if frontend is not None:
        return _answered(frontend.checkbox(message, choices, checked))
    import questionary

    return _ask(questionary.checkbox(
        message,
        choices=[questionary.Choice(t, value=v, checked=v in checked) for t, v in choices],
        output=_output(),
    )) or []


def text(message, flag, what=None, default=""):
    if not interactive():
        _need_terminal(what or message, flag)
    if frontend is not None:
        return _answered(frontend.text(message, default)).strip()
    import questionary

    return _ask(questionary.text(message, default=default, output=_output())).strip()


def secret(message, flag, what=None):
    if not interactive():
        _need_terminal(what or message, flag)
    if frontend is not None:
        return _answered(frontend.secret(message)).strip()
    import questionary

    return _ask(questionary.password(message, output=_output())).strip()


def confirm(summary, level="moderate", word=None):
    """Ask before a change. mild: never asks. moderate: y/N. severe: type `word`.

    --yes skips the question. Without a terminal, a moderate or severe change
    needs --yes (exit 2). Declining raises Cancelled (exit 1)."""
    global confirmed

    if level == "mild" or opts.yes:
        return
    if not interactive():
        raise UsageError("This changes the TV, so it needs confirmation. Pass --yes to go "
                         "ahead, or --dry-run to see what would change.")
    question = f"{summary}\nType '{word}' to go ahead (anything else cancels):" if level == "severe" else summary
    if frontend is not None:
        if level == "severe":
            ok = (frontend.text(question, "") or "").strip() == word
        else:
            ok = bool(frontend.confirm(question))
    else:
        import questionary

        if level == "severe":
            ok = (_ask(questionary.text(question, output=_output())) or "").strip() == word
        else:
            ok = _ask(questionary.confirm(summary, default=False, output=_output()))
    if not ok:
        raise Cancelled("Cancelled, nothing changed.")
    confirmed = True
