# investment-buddy

Aide à la décision d'investissement (CTO IG France). Voir `CLAUDE.md` et `docs/vision.md`.

```powershell
uv sync
uv run uvicorn investment_buddy.web.app:app
```

Then open http://127.0.0.1:8000. Tests: `uv run pytest`.
