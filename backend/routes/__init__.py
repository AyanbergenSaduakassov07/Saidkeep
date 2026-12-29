"""Route registration for the Saidkeep API.

The voice-cloning routers (profiles, generations, captures, stories, effects,
audio, channels, history, speak, transcription, models, cuda, rocm, llm,
cloud, mcp_bindings) are gone rather than stubbed — a registered router that
raises is worse than no router, because it still publishes an endpoint in the
OpenAPI schema that clients can find.

They were unregistered first and left on disk, which is a different thing from
gone: `routes/models.py` still carried HuggingFace download machinery, reachable
the moment anyone added it back to the list below. The files are deleted now,
along with `backend/{backends,services,utils,mcp_shim}` and the PyInstaller
packaging that referenced them. Everything in that cluster only referred to
itself, which is why none of it showed up as broken while it sat there.

``events`` went for the same reason, less obviously: ``GET /events/speak``
streams speak-start/speak-end for the desktop speaking pill. Its emitters
(the MCP speak tool, ``POST /speak``) and its only consumer (DictateWindow)
are both gone, so it would have published a stream that can never emit. The
underlying pub/sub in ``mcp_server.events`` is domain-neutral and stays —
meeting processing progress is the obvious next thing to broadcast over it.
"""

from fastapi import FastAPI


def register_routers(app: FastAPI) -> None:
    """Include all domain routers on the application."""
    from .accounts import router as accounts_router
    from .agenda import router as agenda_router
    from .agent_runs import router as agent_runs_router
    from .agreed_points import guest_router as agreed_guest_router, router as agreed_router
    from .approvals import router as approvals_router
    from .chair import router as chair_router
    from .commitments import router as commitments_router
    from .connectors import router as connectors_router, settings_router as connector_settings_router
    from .consent import router as consent_router
    from .copilot import router as copilot_router
    from .dashboard import router as dashboard_router
    from .decisions import router as decisions_router
    from .documents import router as documents_router
    from .entities import router as entities_router
    from .execution_report import router as execution_report_router
    from .followup import router as followup_router
    from .glossary import router as glossary_router
    from .handover import router as handover_router
    from .health import router as health_router
    from .ledger import router as ledger_router
    from .legal_hold import router as legal_hold_router
    from .live import router as live_router
    from .meetings import router as meetings_router
    from .model_policy import router as model_policy_router
    from .my_work import router as my_work_router
    from .negotiation import router as negotiation_router
    from .observability import router as observability_router
    from .people import router as people_router
    from .pilot_metrics import router as pilot_metrics_router
    from .privacy import router as privacy_router
    from .templates import router as templates_router
    from .weekly_digest import router as weekly_digest_router

    app.include_router(health_router)
    app.include_router(observability_router)
    app.include_router(accounts_router)
    app.include_router(meetings_router)
    app.include_router(decisions_router)
    app.include_router(commitments_router)
    app.include_router(chair_router)
    app.include_router(ledger_router)
    app.include_router(consent_router)
    app.include_router(entities_router)
    app.include_router(agreed_router)
    app.include_router(agreed_guest_router)
    app.include_router(negotiation_router)
    app.include_router(copilot_router)
    app.include_router(documents_router)
    app.include_router(dashboard_router)
    app.include_router(privacy_router)
    app.include_router(live_router)
    app.include_router(approvals_router)
    app.include_router(followup_router)
    app.include_router(legal_hold_router)
    app.include_router(my_work_router)
    app.include_router(people_router)
    app.include_router(agenda_router)
    app.include_router(templates_router)
    app.include_router(execution_report_router)
    app.include_router(pilot_metrics_router)
    app.include_router(agent_runs_router)
    app.include_router(weekly_digest_router)
    app.include_router(handover_router)
    app.include_router(glossary_router)
    app.include_router(model_policy_router)
    app.include_router(connectors_router)
    app.include_router(connector_settings_router)
