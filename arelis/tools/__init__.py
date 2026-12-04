from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from arelis.llm.router import ModelRouter
    from arelis.llm.startup import vl_model_installed
    from arelis.location import build_location
    from arelis.mail import Mailer, load_account
    from arelis.memory import MemoryStore
    from arelis.memory.docs import (
        DEFAULT_CHUNK_CHARS,
        DEFAULT_CHUNK_OVERLAP,
        DEFAULT_MAX_FILE_BYTES,
        DocumentIndexer,
    )
    from arelis.memory.indexer import DEFAULT_EMBED_MODEL
    from arelis.memory.mail_index import MailIndexer
    from arelis.paths import user_data_dir
    from arelis.sms import DEFAULT_MAX_BODY_CHARS
    from arelis.sms_android import AndroidSmsProvider, load_sms_account
    from arelis.tools.agenda import AgendaTool
    from arelis.tools.analyze import AnalyzeTool
    from arelis.tools.base import ToolRegistry
    from arelis.tools.browser_tool import BrowserTool
    from arelis.tools.calculator import CalculatorTool
    from arelis.tools.camera_capture import CameraTool
    from arelis.tools.cas import CasTool
    from arelis.tools.catalog import CatalogTool, catalog_place
    from arelis.tools.clipboard import ClipboardTool
    from arelis.tools.code_workspace import CodeWorkspaceTool
    from arelis.tools.contacts_tool import ContactsTool
    from arelis.tools.data_cell import DataCellTool
    from arelis.tools.desktop_tool import DesktopTool
    from arelis.tools.diagnostics import DiagnosticsTool
    from arelis.tools.diagram import DiagramTool
    from arelis.tools.doc_extract import DocExtractTool
    from arelis.tools.document import DocumentTool
    from arelis.tools.earth_tool import EarthTool
    from arelis.tools.email_send import SendEmailTool
    from arelis.tools.git_info import GitInfoTool
    from arelis.tools.goals import GoalsTool
    from arelis.tools.image import ImageTool
    from arelis.tools.image_edit import ImageEditTool
    from arelis.tools.image_io import CHAT_MAX_EDGE, DEFAULT_MAX_EDGE
    from arelis.tools.inbound_sms import InboundSmsTool
    from arelis.tools.inbox import InboxTool
    from arelis.tools.memory_tool import MemoryTool
    from arelis.tools.notes import NotesTool
    from arelis.tools.ocr import OcrTool
    from arelis.tools.pdf_assemble import PdfAssembleTool
    from arelis.tools.plot import PlotTool
    from arelis.tools.python_exec import PythonTool
    from arelis.tools.recall import RecallTool
    from arelis.tools.remind import RemindTool
    from arelis.tools.research_report import ResearchReportTool
    from arelis.tools.run_script import RunScriptTool
    from arelis.tools.run_task import RunTaskTool
    from arelis.tools.schedule_jobs import ScheduleTool
    from arelis.tools.scrape import ScrapeTool
    from arelis.tools.search import build_search_tool
    from arelis.tools.sentinel_tool import sentinel_tools
    from arelis.tools.sms_send import SendSmsTool
    from arelis.tools.solar_tool import SolarTool
    from arelis.tools.sql_query import SqlTool
    from arelis.tools.tasks import TasksTool
    from arelis.tools.tile import TileTool
    from arelis.tools.transcribe import TranscribeTool
    from arelis.tools.units import UnitsTool
    from arelis.tools.user_location import UserLocationTool
    from arelis.tools.vision import VisionTool
    from arelis.tools.watch import WatchTool
    from arelis.tools.weather import WeatherTool
    from arelis.tools.web import WebFetchTool
    from arelis.workspace import WorkspaceRoots

# Deferred until build_tool_registry() or explicit attribute access so importing a
# single lightweight submodule (e.g. arelis.tools.policy or arelis.tools.gpu_lease)
# does not pull in Pint, sympy, matplotlib, astropy, pandas, or all 50+ tools.
_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    "ModelRouter": ("arelis.llm.router", "ModelRouter"),
    "vl_model_installed": ("arelis.llm.startup", "vl_model_installed"),
    "build_location": ("arelis.location", "build_location"),
    "Mailer": ("arelis.mail", "Mailer"),
    "load_account": ("arelis.mail", "load_account"),
    "MemoryStore": ("arelis.memory", "MemoryStore"),
    "DEFAULT_CHUNK_CHARS": ("arelis.memory.docs", "DEFAULT_CHUNK_CHARS"),
    "DEFAULT_CHUNK_OVERLAP": ("arelis.memory.docs", "DEFAULT_CHUNK_OVERLAP"),
    "DEFAULT_MAX_FILE_BYTES": ("arelis.memory.docs", "DEFAULT_MAX_FILE_BYTES"),
    "DocumentIndexer": ("arelis.memory.docs", "DocumentIndexer"),
    "DEFAULT_EMBED_MODEL": ("arelis.memory.indexer", "DEFAULT_EMBED_MODEL"),
    "MailIndexer": ("arelis.memory.mail_index", "MailIndexer"),
    "user_data_dir": ("arelis.paths", "user_data_dir"),
    "DEFAULT_MAX_BODY_CHARS": ("arelis.sms", "DEFAULT_MAX_BODY_CHARS"),
    "AndroidSmsProvider": ("arelis.sms_android", "AndroidSmsProvider"),
    "load_sms_account": ("arelis.sms_android", "load_sms_account"),
    "AgendaTool": ("arelis.tools.agenda", "AgendaTool"),
    "AnalyzeTool": ("arelis.tools.analyze", "AnalyzeTool"),
    "ToolRegistry": ("arelis.tools.base", "ToolRegistry"),
    "BrowserTool": ("arelis.tools.browser_tool", "BrowserTool"),
    "CalculatorTool": ("arelis.tools.calculator", "CalculatorTool"),
    "CameraTool": ("arelis.tools.camera_capture", "CameraTool"),
    "CasTool": ("arelis.tools.cas", "CasTool"),
    "CatalogTool": ("arelis.tools.catalog", "CatalogTool"),
    "catalog_place": ("arelis.tools.catalog", "catalog_place"),
    "ClipboardTool": ("arelis.tools.clipboard", "ClipboardTool"),
    "CodeWorkspaceTool": ("arelis.tools.code_workspace", "CodeWorkspaceTool"),
    "ContactsTool": ("arelis.tools.contacts_tool", "ContactsTool"),
    "DataCellTool": ("arelis.tools.data_cell", "DataCellTool"),
    "DesktopTool": ("arelis.tools.desktop_tool", "DesktopTool"),
    "DiagnosticsTool": ("arelis.tools.diagnostics", "DiagnosticsTool"),
    "DiagramTool": ("arelis.tools.diagram", "DiagramTool"),
    "DocExtractTool": ("arelis.tools.doc_extract", "DocExtractTool"),
    "DocumentTool": ("arelis.tools.document", "DocumentTool"),
    "EarthTool": ("arelis.tools.earth_tool", "EarthTool"),
    "SendEmailTool": ("arelis.tools.email_send", "SendEmailTool"),
    "GitInfoTool": ("arelis.tools.git_info", "GitInfoTool"),
    "GoalsTool": ("arelis.tools.goals", "GoalsTool"),
    "ImageTool": ("arelis.tools.image", "ImageTool"),
    "ImageEditTool": ("arelis.tools.image_edit", "ImageEditTool"),
    "CHAT_MAX_EDGE": ("arelis.tools.image_io", "CHAT_MAX_EDGE"),
    "DEFAULT_MAX_EDGE": ("arelis.tools.image_io", "DEFAULT_MAX_EDGE"),
    "InboundSmsTool": ("arelis.tools.inbound_sms", "InboundSmsTool"),
    "InboxTool": ("arelis.tools.inbox", "InboxTool"),
    "MemoryTool": ("arelis.tools.memory_tool", "MemoryTool"),
    "NotesTool": ("arelis.tools.notes", "NotesTool"),
    "OcrTool": ("arelis.tools.ocr", "OcrTool"),
    "PdfAssembleTool": ("arelis.tools.pdf_assemble", "PdfAssembleTool"),
    "PlotTool": ("arelis.tools.plot", "PlotTool"),
    "PythonTool": ("arelis.tools.python_exec", "PythonTool"),
    "RecallTool": ("arelis.tools.recall", "RecallTool"),
    "RemindTool": ("arelis.tools.remind", "RemindTool"),
    "ResearchReportTool": ("arelis.tools.research_report", "ResearchReportTool"),
    "RunScriptTool": ("arelis.tools.run_script", "RunScriptTool"),
    "RunTaskTool": ("arelis.tools.run_task", "RunTaskTool"),
    "ScheduleTool": ("arelis.tools.schedule_jobs", "ScheduleTool"),
    "ScrapeTool": ("arelis.tools.scrape", "ScrapeTool"),
    "build_search_tool": ("arelis.tools.search", "build_search_tool"),
    "sentinel_tools": ("arelis.tools.sentinel_tool", "sentinel_tools"),
    "SendSmsTool": ("arelis.tools.sms_send", "SendSmsTool"),
    "SolarTool": ("arelis.tools.solar_tool", "SolarTool"),
    "SqlTool": ("arelis.tools.sql_query", "SqlTool"),
    "TasksTool": ("arelis.tools.tasks", "TasksTool"),
    "TileTool": ("arelis.tools.tile", "TileTool"),
    "TranscribeTool": ("arelis.tools.transcribe", "TranscribeTool"),
    "UnitsTool": ("arelis.tools.units", "UnitsTool"),
    "UserLocationTool": ("arelis.tools.user_location", "UserLocationTool"),
    "VisionTool": ("arelis.tools.vision", "VisionTool"),
    "WatchTool": ("arelis.tools.watch", "WatchTool"),
    "WeatherTool": ("arelis.tools.weather", "WeatherTool"),
    "WebFetchTool": ("arelis.tools.web", "WebFetchTool"),
    "WorkspaceRoots": ("arelis.workspace", "WorkspaceRoots"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_IMPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value


def _ensure_registry_imports() -> None:
    g = globals()
    for name in _LAZY_IMPORTS:
        if name not in g:
            __getattr__(name)


def build_tool_registry(
    config: dict[str, Any],
    workspace: WorkspaceRoots | None = None,
    *,
    allow_send: bool = True,
    attended: bool | None = None,
    memory_store: MemoryStore | None = None,
    provider: Any | None = None,
    router: ModelRouter | None = None,
) -> ToolRegistry:
    """Assemble the tools this config enables.

    Every registered tool is offered to the model, so a tool disabled here is
    genuinely unavailable rather than merely discouraged. The workspace tool is
    always registered: without file access most of what Arelis is for stops
    working, and its write actions are already behind the confirm gate.

    Pass the same WorkspaceRoots instance the orchestrator and UI hold so the
    active project stays shared.

    Two flags used to be one. ``allow_send`` is outbound mail and SMS (and
    schedule, which exists to deliver mail). ``attended`` is "a person is
    here to read an Allow card": archive, vision, browser, desktop, solar, earth,
    plot, diagram, document, clipboard, OCR, tile, research, agenda, contacts.

    Desktop registers only on Windows. Vision and camera register only when
    the llama.cpp launch line names an mmproj file that is already on disk.
    Mail and SMS stay on their own accounts. A tool left out here is not in
    the session list at all.

    When ``attended`` is omitted it follows ``allow_send``, so every existing
    caller keeps the same registry. Jobs pass ``allow_send=False`` and get
    ``attended=False`` for free. Comfy ``image`` and deterministic
    ``image_edit`` stay registered unattended, tests pin that; the job
    runner skips the card rather than hiding the tool.

    memory_store is the same archive SessionMemory writes through in the UI and
    CLI. Archive tools (recall, memory) are registered only when a person is
    present (attended) or when a store is passed in explicitly. The job
    runner passes neither, so an unattended turn cannot search chat or write
    facts into an emailed digest.
    """
    if attended is None:
        attended = allow_send
    _ensure_registry_imports()
    registry = ToolRegistry()
    workspace = workspace or WorkspaceRoots.from_config(config)
    tools_cfg = config.get("tools", {})
    agent_cfg = config.get("agent", {})
    web_cfg = tools_cfg.get("web", {})
    scrape_cfg = tools_cfg.get("scrape", {})
    search_cfg = tools_cfg.get("search", {})
    image_cfg = tools_cfg.get("image", {})
    vision_cfg = tools_cfg.get("vision") or {}
    ua = web_cfg.get("user_agent", "ArelisResearchBot/0.1")
    block_private = bool(agent_cfg.get("block_private_urls", True))
    research_cfg = tools_cfg.get("research") or {}

    archive: MemoryStore | None = None
    if attended or memory_store is not None:
        archive = memory_store or MemoryStore()
        embed_model = str(
            (config.get("memory") or {}).get("embed_model") or DEFAULT_EMBED_MODEL
        )
        embed = None
        embed_available = None
        embed_missing_note = None
        embed_url = (
            str(getattr(provider, "embed_url", "") or "").strip()
            if provider is not None
            else ""
        )
        # Embeddings live on embed_url. Do not probe /v1/models on the chat server.
        if provider is not None and embed_url:

            async def _embed(model: str, texts: list[str]) -> list[list[float]]:
                return await provider.embed(model, texts)

            async def _embed_available() -> bool:
                refresh = getattr(provider, "refresh_embeds", None)
                if callable(refresh):
                    return bool(await refresh())
                return bool(getattr(provider, "embeds", False))

            embed = _embed
            embed_available = _embed_available
            embed_missing_note = " Semantic search is off; using keywords only."
        mem_cfg = config.get("memory") or {}
        docs_cfg = mem_cfg.get("docs") or {}
        mail_mem_cfg = mem_cfg.get("mail") or {}
        email_cfg = tools_cfg.get("email") or {}
        index_docs_fn = None
        index_mail_fn = None
        if bool(docs_cfg.get("enabled", True)):
            doc_ix = DocumentIndexer(
                archive,
                workspace,
                max_file_bytes=int(
                    docs_cfg.get("max_file_bytes", DEFAULT_MAX_FILE_BYTES)
                ),
                chunk_chars=int(docs_cfg.get("chunk_chars", DEFAULT_CHUNK_CHARS)),
                chunk_overlap=int(
                    docs_cfg.get("chunk_overlap", DEFAULT_CHUNK_OVERLAP)
                ),
            )

            def index_docs_fn(
                path: str | None = None,
            ) -> tuple[int, int]:
                return doc_ix.sync_now(under=path)

        if bool(mail_mem_cfg.get("enabled", False)):
            mail_account = load_account()
            if mail_account is not None:
                mail_ix = MailIndexer(
                    archive,
                    mail_account,
                    host=str(email_cfg.get("imap_host", "imap.gmail.com")),
                    port=int(email_cfg.get("imap_port", 993)),
                    timeout_s=float(email_cfg.get("timeout_s", 30)),
                    max_messages=int(mail_mem_cfg.get("max_messages", 40)),
                    retention_days=int(mail_mem_cfg.get("retention_days", 30)),
                    max_body_chars=int(mail_mem_cfg.get("max_body_chars", 4000)),
                    min_interval_s=float(mail_mem_cfg.get("min_interval_s", 900)),
                )

                def index_mail_fn() -> int:
                    return mail_ix.sync_batch(force=True)

        registry.register(
            RecallTool(
                archive,
                embed=embed,
                embed_model=embed_model,
                embed_available=embed_available,
                embed_missing_note=embed_missing_note,
                index_docs=index_docs_fn,
                index_mail=index_mail_fn,
            )
        )
        registry.register(MemoryTool(archive))
        if tools_cfg.get("tasks", {}).get("enabled", True):
            registry.register(TasksTool(archive))
        if tools_cfg.get("goals", {}).get("enabled", True):
            registry.register(GoalsTool(archive))
        # Contact book edits need a person present for the confirm card.
        registry.register(ContactsTool())

    web_fetch_tool: WebFetchTool | None = None
    if web_cfg.get("enabled", True):
        web_fetch_tool = WebFetchTool(
            user_agent=ua,
            timeout_s=web_cfg.get("timeout_s", 30),
            block_private_urls=block_private,
            offer_browser=bool(attended),
        )
        registry.register(web_fetch_tool)
    scrape_tool: ScrapeTool | None = None
    if scrape_cfg.get("enabled", True):
        scrape_tool = ScrapeTool(
            user_agent=ua,
            timeout_s=web_cfg.get("timeout_s", 30),
            max_chars=scrape_cfg.get("max_chars", 120000),
            block_private_urls=block_private,
            follow_siblings=bool(scrape_cfg.get("follow_siblings", True)),
            offer_browser=bool(attended),
        )
        registry.register(scrape_tool)
    search_tool = None
    if search_cfg.get("enabled", True):
        search_tool = build_search_tool(
            search_cfg,
            timeout_s=float(web_cfg.get("timeout_s", 30)),
        )
        registry.register(search_tool)
    # Attended multi-source research disposer. Needs search + scrape; unattended
    # jobs skip it (attended=False).
    if (
        attended
        and research_cfg.get("enabled", True)
        and search_tool is not None
        and scrape_tool is not None
    ):
        out = research_cfg.get("output_dir", "outputs/research")
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = user_data_dir() / out_path
        registry.register(
            ResearchReportTool(
                search_tool,
                scrape_tool,
                fetch=web_fetch_tool,
                max_sources=int(research_cfg.get("max_sources", 8)),
                max_chars_per_source=int(
                    research_cfg.get("max_chars_per_source", 4000)
                ),
                output_dir=out_path,
            )
        )
    # Texts leave through the user's own phone, not through the mail account,
    # so SMS is registered on its own credentials. Configuring email does not
    # configure SMS, and losing one does not take the other down with it.
    sms_cfg = tools_cfg.get("sms") or {}
    if sms_cfg.get("enabled", True):
        # None when the phone is not paired. Both tools then stay unregistered,
        # so she says she cannot text rather than offering a tool that fails.
        sms_account = load_sms_account()
        if sms_account is not None:
            registry.register(InboundSmsTool())
            if allow_send:
                registry.register(
                    SendSmsTool(
                        AndroidSmsProvider(
                            sms_account,
                            timeout_s=float(sms_cfg.get("timeout_s", 30)),
                            live=True,
                        ),
                        max_body_chars=int(
                            sms_cfg.get("max_body_chars", DEFAULT_MAX_BODY_CHARS)
                        ),
                    )
                )

    email_cfg = tools_cfg.get("email", {})
    inbox_tool: InboxTool | None = None
    if email_cfg.get("enabled", True):
        # None when data/secrets.yaml is absent or blank. Both tools then stay
        # unregistered, so she says she cannot do email rather than offering a
        # tool that fails on every call.
        account = load_account()
        if account is not None:
            timeout = float(email_cfg.get("timeout_s", 30))
            mailer = Mailer(
                account,
                host=email_cfg.get("smtp_host", "smtp.gmail.com"),
                port=int(email_cfg.get("smtp_port", 587)),
                from_name=email_cfg.get("from_name", "Arelis"),
                timeout_s=timeout,
            )
            if allow_send:
                registry.register(SendEmailTool(account, mailer, workspace=workspace))
            inbox_tool = InboxTool(
                account,
                host=email_cfg.get("imap_host", "imap.gmail.com"),
                port=int(email_cfg.get("imap_port", 993)),
                timeout_s=timeout,
                max_messages=int(email_cfg.get("max_messages", 20)),
                max_body_chars=int(email_cfg.get("max_body_chars", 4000)),
                allow_mutate=allow_send,
            )
            registry.register(inbox_tool)
            # Scheduling exists to deliver mail, so it follows the same gate.
            # A job the runner cannot email is a job that does nothing.
            if allow_send and tools_cfg.get("schedule", {}).get("enabled", True):
                registry.register(ScheduleTool())
    # Agenda: local cache always, Google/Outlook when connected. Writes need
    # Allow; unattended jobs do not get this tool (attended=False).
    #
    # tools.briefing.enabled is still read here. The briefing tool is gone, but
    # that key also stands for "keep the calendar side of the briefing working",
    # and a user who disabled the calendar while leaving briefings on still wants
    # the agenda the digest is built from.
    cal_cfg = tools_cfg.get("calendar") or {}
    if attended and (
        cal_cfg.get("enabled", True)
        or tools_cfg.get("briefing", {}).get("enabled", True)
    ):
        registry.register(AgendaTool(config))
    # Clipboard read needs a person for the Allow card (privacy).
    if attended and (tools_cfg.get("clipboard") or {}).get("enabled", True):
        registry.register(
            ClipboardTool(
                max_chars=int((tools_cfg.get("clipboard") or {}).get("max_chars", 8000)),
            )
        )
    # CPU Tesseract OCR (+ optional screen grab). Attended + confirm_vision.
    ocr_cfg = tools_cfg.get("ocr") or {}
    if attended and ocr_cfg.get("enabled", True):
        out = ocr_cfg.get("output_dir") or "outputs/images"
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = user_data_dir() / out_path
        registry.register(
            OcrTool(
                workspace,
                output_dir=out_path,
                max_chars=int(ocr_cfg.get("max_chars", 12_000)),
            )
        )
    registry.register(CalculatorTool())
    cell_cfg = tools_cfg.get("python_cell") or {}
    registry.register(
        PythonTool(workspace, science_io=bool(cell_cfg.get("science_io", False)))
    )
    registry.register(DiagnosticsTool())
    registry.register(WatchTool())
    for tool in sentinel_tools():
        registry.register(tool)
    if tools_cfg.get("cas", {}).get("enabled", True):
        registry.register(CasTool())
    if tools_cfg.get("units", {}).get("enabled", True):
        registry.register(UnitsTool())
    # Named catalogs (arXiv / Horizons / APOD / ADS). Read, no Allow.
    # Jobs included — the user aimed the scheduled ask. APOD/ADS fail
    # honestly until a free key is pasted.
    if tools_cfg.get("catalog", {}).get("enabled", True):
        registry.register(CatalogTool(location=catalog_place(config)))
    if attended and tools_cfg.get("solar", {}).get("enabled", True):
        registry.register(SolarTool())
    if attended and tools_cfg.get("earth", {}).get("enabled", True):
        registry.register(EarthTool())
    # Charts write a PNG in the workspace, no card (#281). Jobs still skip.
    if attended and (tools_cfg.get("plot") or {}).get("enabled", True):
        registry.register(PlotTool(workspace, None))
    # Text diagrams write SVG and PNG (Allow). Jobs skip.
    if attended and (tools_cfg.get("diagram") or {}).get("enabled", True):
        registry.register(DiagramTool(workspace, None))
    # Reads and charts in the workspace folder, under results/. Jobs skip.
    if attended and (tools_cfg.get("data_cell") or {}).get("enabled", True):
        registry.register(DataCellTool(workspace))
    # PDF / Word / Excel / CSV / markdown. Allow. Jobs skip — nobody is there
    # to approve a file landing on disk.
    if attended and (tools_cfg.get("document") or {}).get("enabled", True):
        registry.register(DocumentTool(workspace, None))
    if attended and (tools_cfg.get("pdf") or {}).get("enabled", True):
        registry.register(PdfAssembleTool(workspace))
    registry.register(CodeWorkspaceTool(workspace))
    # Same notes/ folder `keep this:` already writes. Always on with workspace.
    if tools_cfg.get("notes", {}).get("enabled", True):
        registry.register(NotesTool(workspace))
    if attended and tools_cfg.get("remind", {}).get("enabled", True):
        registry.register(RemindTool())
    if attended and tools_cfg.get("transcribe", {}).get("enabled", True):
        registry.register(
            TranscribeTool(
                workspace,
                stt=config.get("_stt"),
            )
        )
    # Read-only git; same roots as workspace. Always on when workspace is.
    registry.register(GitInfoTool(workspace))
    # Project .py under workspace. Attended only — jobs must not start a
    # user script. Allow card / spoken grant; not the locked python cell.
    run_cfg = tools_cfg.get("run_script") or {}
    if attended and run_cfg.get("enabled", True):
        python = str(run_cfg.get("python") or "").strip() or None
        registry.register(RunScriptTool(workspace, python=python))
        registry.register(RunTaskTool(workspace, python=python))
    if tools_cfg.get("analyze", {}).get("enabled", True):
        registry.register(AnalyzeTool(workspace))
    if tools_cfg.get("sql", {}).get("enabled", True):
        registry.register(
            SqlTool(
                workspace,
                memory_path=archive.path if archive is not None else None,
            )
        )
    doc_cfg = tools_cfg.get("doc_extract") or {}
    if doc_cfg.get("enabled", True):
        # Do not look at pages inside this tool. A 17-page homework PDF
        # plus the chat model already on the card is a silent multi-minute
        # hang on "reading the document". Extract the JPEGs; the next
        # round looks at a few pages on purpose.
        registry.register(
            DocExtractTool(
                workspace,
                max_chars=int(doc_cfg.get("max_chars", 20_000)),
            )
        )
    # location.enabled false skips the prompt line (config["_location"] stays
    # unset). The location tool then says location is off and shares no
    # place, country, or time zone. A named-city forecast still works.
    # Network lookup stays off unless location.network.enabled is set.
    loc = config.get("_location")
    if loc is None:
        loc = build_location(config)
    registry.register(UserLocationTool(loc))
    registry.register(WeatherTool(loc))
    if image_cfg.get("enabled", True):
        out = image_cfg.get("output_dir", "outputs/images")
        out_path = Path(out)
        if not out_path.is_absolute():
            out_path = user_data_dir() / out_path
        launch_cwd = str(image_cfg.get("launch_cwd") or "").strip()
        if launch_cwd and not Path(launch_cwd).is_absolute():
            launch_cwd = str((user_data_dir() / launch_cwd).resolve())
        registry.register(
            ImageTool(
                comfy_url=image_cfg.get("comfy_url", "http://127.0.0.1:8188"),
                output_dir=str(out_path.resolve()),
                auto_start=bool(image_cfg.get("auto_start", False)),
                launch_command=str(image_cfg.get("launch_command") or ""),
                launch_cwd=launch_cwd,
                startup_timeout_s=float(image_cfg.get("startup_timeout_s", 120)),
                workspace=workspace,
                checkpoint=str(image_cfg.get("checkpoint") or ""),
                default_width=int(image_cfg.get("default_width") or 768),
                default_height=int(image_cfg.get("default_height") or 768),
                steps=int(image_cfg.get("steps") or 25),
                cfg=float(image_cfg.get("cfg") or 7.0),
                sampler=str(image_cfg.get("sampler") or "euler"),
                default_n=int(image_cfg.get("n") or 1),
                backend=str(image_cfg.get("backend") or "sdcpp"),
                config=config,
            )
        )
    # Deterministic pixel work: no model, no GPU, no network. Registered even
    # for unattended jobs, because resizing a file cannot go anywhere or ask
    # anyone anything — unlike vision, which needs somebody present to Allow.
    if (tools_cfg.get("image_edit") or {}).get("enabled", True):
        registry.register(ImageEditTool(workspace))
    # Single-frame VL: attended only (Allow card). Jobs skip (attended=False).
    # Same gate as startup: the launch line's mmproj file, not a model list.
    if (
        attended
        and vision_cfg.get("enabled", True)
        and router is not None
        and vl_model_installed(config)
    ):
        models_cfg = config.get("models") or {}
        vl_model = str(
            vision_cfg.get("model")
            or models_cfg.get("vision")
            or "qwen2.5vl:3b"
        ).strip()
        num_ctx = int(vision_cfg.get("num_ctx") or 4096)

        async def _vision_available() -> bool:
            return vl_model_installed(config)

        registry.register(
            VisionTool(
                workspace,
                router,
                model=vl_model,
                num_ctx=num_ctx,
                model_available=_vision_available,
                max_edge=int(vision_cfg.get("max_edge") or DEFAULT_MAX_EDGE),
                chat_max_edge=int(
                    vision_cfg.get("chat_max_edge") or CHAT_MAX_EDGE
                ),
            )
        )
        # Look-on-ask webcam stills — same Allow gate as vision; UI owns capture.
        registry.register(CameraTool(config))
    # User-browser drive: attended turns only (jobs have nobody to Allow).
    browser_cfg = tools_cfg.get("browser") or {}
    if attended and browser_cfg.get("enabled", True):
        from arelis.browser.session import BrowserSession

        aliases_raw = browser_cfg.get("aliases") or {}
        aliases = {
            str(k).strip().lower(): str(v).strip()
            for k, v in aliases_raw.items()
            if str(k).strip() and str(v).strip()
        }
        session = BrowserSession(
            cdp_url=str(browser_cfg.get("cdp_url") or "http://127.0.0.1:9222"),
            max_snapshot_chars=int(browser_cfg.get("max_snapshot_chars") or 6000),
            max_read_chars=int(browser_cfg.get("max_read_chars") or 3500),
            fresh_profile=bool(browser_cfg.get("fresh_profile", False)),
        )
        registry.register(
            BrowserTool(session, aliases=aliases, workspace=workspace)
        )
    desktop_cfg = tools_cfg.get("desktop") or {}
    if (
        attended
        and desktop_cfg.get("enabled", True)
        and _session_platform(config) == "win32"
    ):
        aliases_raw = desktop_cfg.get("aliases") or {}
        aliases = {
            str(k).strip().lower(): str(v).strip()
            for k, v in aliases_raw.items()
            if str(k).strip() and str(v).strip()
        }
        from arelis.desktop.session import DesktopSession

        registry.register(DesktopTool(DesktopSession(aliases=aliases), aliases=aliases))
    # View-menu tiles. Attended only — there is no window in a job.
    if attended:
        registry.register(TileTool())
    _register_load_tools(registry, config)
    return registry


def _register_load_tools(registry: ToolRegistry, config: dict[str, Any]) -> None:
    """Register load_tools only for tail and front. Off stays unregistered."""
    from arelis.core.tool_surface import _tool_loading_mode
    from arelis.tools.load_tools import LoadTools

    agent = config.get("agent")
    mode = _tool_loading_mode(agent if isinstance(agent, dict) else None)
    if mode == "off":
        return
    registry.register(LoadTools(registry, config))


def _session_platform(config: dict[str, Any]) -> str:
    """Host platform, unless a profile test pinned one for this build."""
    forced = config.get("_session_platform")
    if isinstance(forced, str) and forced.strip():
        return forced.strip()
    return sys.platform
