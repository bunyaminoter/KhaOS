"""CLI entrypoint for KhaOS Brain."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from khaos_brain import __version__
from khaos_brain.agent import Agent, turkish_lower
from khaos_brain.audio.tts import EdgeTTS, NullTTS, TTSBackend, WindowsSapiTTS
from khaos_brain.config import BrainSettings, get_config_dir, load_brain_settings, resolve_core_token
from khaos_brain.core_client import CoreAuthError, CoreClient, CoreClientError
from khaos_brain.llm import create_provider
from khaos_brain.state import VoiceStateTracker
from khaos_brain.tools import build_tool_specs


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser for khaos-brain."""
    parser = argparse.ArgumentParser(
        prog="khaos-brain",
        description="KhaOS Brain — Turkish voice assistant and LLM tool-calling agent.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="Interactive text REPL mode")
    mode.add_argument("--once", metavar="TEXT", help="Run a single text command and exit")
    mode.add_argument("--voice", action="store_true", help="Continuous voice mode (default)")
    mode.add_argument(
        "--list-tools",
        action="store_true",
        help="Connect to KhaOS Core and list encoded LLM tool names",
    )
    mode.add_argument(
        "--connect-google",
        action="store_true",
        help="Connect read-only Gmail & Google Calendar via OAuth2 browser consent",
    )

    parser.add_argument("--no-wake", action="store_true", help="Disable wake-word in voice mode")
    parser.add_argument(
        "--wake-mode",
        choices=["whisper", "openwakeword"],
        help="Override wake-word engine (default: whisper)",
    )
    parser.add_argument("--no-ptt", action="store_true", help="Disable push-to-talk hotkey")
    parser.add_argument("--no-tts", action="store_true", help="Disable Edge-TTS audio playback")
    parser.add_argument("--tts", action="store_true", help="Enable Edge-TTS in --text/--once modes")
    parser.add_argument("--provider", choices=["ollama", "gemini", "groq", "fake"], help="Override LLM provider")
    parser.add_argument("--model", help="Override active LLM model name")
    parser.add_argument("--core-url", help="Override KhaOS Core WebSocket URL")
    return parser


def _make_tts(settings: BrainSettings, enabled: bool) -> TTSBackend:
    if not enabled:
        return NullTTS()
    if settings.tts_engine == "sapi":
        return WindowsSapiTTS()
    return EdgeTTS(
        voice=settings.tts_voice,
        pitch=settings.tts_pitch,
        rate=settings.tts_rate,
    )


async def _run_text_repl(agent: Agent, tts: TTSBackend | None) -> None:
    print("KhaOS Brain metin modu. Çıkmak için 'çık' veya 'exit' yazın.", flush=True)
    while True:
        try:
            line = await asyncio.to_thread(input, "Sen> ")
        except (EOFError, KeyboardInterrupt):
            print("", flush=True)
            break

        text = line.strip()
        if not text:
            continue
        if turkish_lower(text) in {"çık", "exit", "quit", "q"}:
            break

        reply = await agent.handle(text)
        if tts is not None and not isinstance(tts, NullTTS):
            print(f"KhaOS> {reply}", flush=True)
            await tts.say(reply)
        else:
            print(f"KhaOS> {reply}", flush=True)


async def _run_async(args: argparse.Namespace, settings: BrainSettings) -> int:
    token = resolve_core_token(settings)
    core = CoreClient(settings.core_url, token)

    try:
        await core.connect()
    except CoreAuthError as exc:
        print(f"Kimlik doğrulama hatası: {exc}", file=sys.stderr)
        return 1
    except (CoreClientError, OSError) as exc:
        print(f"KhaOS Core'a bağlanılamadı ({settings.core_url}): {exc}", file=sys.stderr)
        return 1

    try:
        if args.list_tools:
            schemas = await core.list_actions()
            specs = build_tool_specs(schemas)
            for spec in specs:
                flag = " [dangerous]" if spec.dangerous else ""
                print(f"{spec.name_encoded} ({spec.action_name}){flag}: {spec.description}")
            return 0

        provider = create_provider(settings)
        agent = Agent(core, provider, settings)
        await agent.start()

        if args.once is not None:
            reply = await agent.handle(args.once)
            print(reply, flush=True)
            if args.tts and not args.no_tts:
                await _make_tts(settings, enabled=True).say(reply)
            return 0

        if args.text:
            tts = _make_tts(settings, enabled=bool(args.tts and not args.no_tts))
            await _run_text_repl(agent, tts)
            return 0

        from khaos_brain.audio.stt import WhisperSTT
        from khaos_brain.http_bridge import BrainHttpBridge
        from khaos_brain.voice_loop import run_voice

        if settings.provider == "ollama":
            model_name = settings.ollama_model
        elif settings.provider == "groq":
            model_name = settings.groq_model
        else:
            model_name = settings.gemini_model
        voice_state = VoiceStateTracker(model=model_name)

        stt = WhisperSTT(settings)
        print("Whisper modeli hazırlanıyor...", flush=True)
        await asyncio.to_thread(stt.warmup)
        print(f"STT hazır (cihaz={stt.active_device}).", flush=True)
        voice_state.stt_device = stt.active_device or ""

        tts = _make_tts(settings, enabled=not args.no_tts)

        bridge: BrainHttpBridge | None = None
        if settings.bridge_enabled:
            bridge = BrainHttpBridge(
                agent,
                token,
                host=settings.bridge_host,
                port=settings.bridge_port,
                state=voice_state,
                stt=stt,
                tts=tts,
                stt_prompt=settings.stt_command_prompt or None,
            )
            await bridge.start()

        try:
            await run_voice(
                agent,
                settings,
                use_wake=not args.no_wake,
                use_ptt=not args.no_ptt,
                tts=tts,
                stt_override=stt,
                state=voice_state,
            )
        finally:
            if bridge is not None:
                await bridge.stop()
        return 0
    finally:
        await core.close()


def main(argv: list[str] | None = None) -> None:
    """Parse arguments, load BrainSettings, and run the selected mode."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    args = build_parser().parse_args(argv)
    if args.connect_google:
        from khaos_brain.integrations.google_workspace import GoogleWorkspaceClient

        try:
            res = GoogleWorkspaceClient().connect_interactive()
            print(f"Google hesabı bağlandı: {res['token_path']}", flush=True)
            raise SystemExit(0)
        except Exception as exc:
            print(f"Google bağlantısı başarısız: {exc}", file=sys.stderr)
            raise SystemExit(1)

    settings = load_brain_settings()

    if args.wake_mode:
        settings.wake_mode = args.wake_mode
    if args.provider:
        settings.provider = args.provider
    if args.model:
        if settings.provider == "ollama":
            settings.ollama_model = args.model
        elif settings.provider == "gemini":
            settings.gemini_model = args.model
    if args.core_url:
        settings.core_url = args.core_url

    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        logs_dir = get_config_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        err_handler = logging.FileHandler(logs_dir / "errors.log", encoding="utf-8")
        err_handler.setLevel(logging.ERROR)
        err_handler.setFormatter(
            logging.Formatter("%(asctime)s [ERROR] %(name)s: %(message)s")
        )
        handlers.append(err_handler)
    except OSError:
        pass

    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )
    for noisy_logger in ("faster_whisper", "httpx", "httpx2", "httpcore", "comtypes"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
    logging.getLogger(__name__).debug("Starting KhaOS Brain v%s", __version__)

    try:
        code = asyncio.run(_run_async(args, settings))
    except KeyboardInterrupt:
        code = 0
    except Exception as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        code = 1
    raise SystemExit(code)


if __name__ == "__main__":
    main()
