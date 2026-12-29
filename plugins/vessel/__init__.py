"""vessel: give Hermes a phone as its body.

The phone app streams microphone audio to this plugin. The plugin opens an
OpenAI Realtime voice session with the user's ChatGPT (Codex) sign-in through
the Hermes plugin SDK, relays audio both ways, and hands real
work to Hermes through its API server.
"""

from __future__ import annotations

from hermes_sdk import CliArgument, CliContext, CliResult, Plugin

plugin = Plugin()


def _server(ctx: CliContext):
    try:
        from . import vessel_server as cs
    except ImportError:  # flat-module load
        import vessel_server as cs
    cs.configure(ctx.services)
    return cs


@plugin.cli_command("vessel", description="Phone vessel: a realtime voice link between a phone and Hermes")
def vessel(ctx: CliContext, args):
    return CliResult("Usage: hermes vessel <serve|selftest|pair|local>", 2)


@plugin.cli_command("vessel serve", description="Run the phone link server", arguments=(
    CliArgument("--host", default="127.0.0.1"),
    CliArgument("--port", kind=int, default=8796),
))
def serve(ctx: CliContext, args):
    return CliResult(status=_server(ctx).cli_serve(args["host"], args["port"], wait=ctx.wait))


@plugin.cli_command(
    "vessel selftest", description="Open one voice session and save a spoken reply (no phone needed)", arguments=(
        CliArgument("--voice", help="Voice to use for this test (default: the configured voice)"),
        CliArgument("--say", help="Have the voice say this exact line (handy for comparing voices)"),
        CliArgument("--out", help="Where to save the WAV (default: the plugin data dir)"),
    ))
def selftest(ctx: CliContext, args):
    return CliResult(status=_server(ctx).cli_selftest(voice=args["voice"], say=args["say"], out=args["out"]))


@plugin.cli_command("vessel pair", description="Print the pairing link to open on the phone")
def pair(ctx: CliContext, args):
    return CliResult(status=_server(ctx).cli_pair())


@plugin.cli_command(
    "vessel local", description="Connect (or check, or turn off) the private Local voice on your own GPU", arguments=(
        CliArgument("--url", help="the duplex worker, e.g. ws://gpu-box:8797/ws (printed by install.sh)"),
        CliArgument("--token-file", help="file holding the worker's token (from install.sh); asked for if omitted"),
        CliArgument("--stt", help="speech-to-text URL (default: same host, port 8798)"),
        CliArgument("--router", help="hand-off model URL (default: same host, port 8799)"),
        CliArgument("--off", flag=True, help="remove the Local voice from this server"),
        CliArgument("--rerecord", flag=True, help="record every voice's preview and fillers again"),
    ))
def local(ctx: CliContext, args):
    def ask(prompt: str) -> str:
        return (ctx.ui.ask(prompt, secret=True) or "") if ctx.interactive else ""

    return CliResult(status=_server(ctx).cli_local(
        url=args["url"], token_file=args["token_file"], stt=args["stt"], router=args["router"], off=args["off"],
        force=args["rerecord"], ask=ask))
