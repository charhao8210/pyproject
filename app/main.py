from __future__ import annotations

import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .cpp_runner import CppCompilationError, CppToolchainError
from .chooser import character_maps, computed_first, ranked_candidates
from .models import CandidatesRequest, DebugRequest, DebugResponse
from .runner import ExecutionTimeoutError, WorkerExecutionError, run_debugger
from .validator import SourceValidationError


BASE_DIR = Path(__file__).resolve().parent

app = FastAPI(title="Code Visual Debugger", version="1.1.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


def _asset_version() -> str:
    """Changes whenever a static file changes.

    The page adds it to its CSS/JS URLs, so a browser never pairs a new page with a
    cached old script (an old app.js looking up removed buttons stops at its first line).
    """
    static = BASE_DIR / "static"
    return format(max(path.stat().st_mtime_ns for path in static.iterdir() if path.is_file()), "x")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    response = templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"asset_version": _asset_version()},
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/help", response_class=HTMLResponse)
async def help_page(request: Request) -> HTMLResponse:
    """How to use the debugger, and every term it shows (the list lives in static/terms.js)."""
    response = templates.TemplateResponse(
        request=request,
        name="help.html",
        context={"asset_version": _asset_version()},
    )
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.post("/api/candidates")
def candidates(payload: CandidatesRequest) -> dict:
    """Variables of the code that fit each chooser slot, read before Run (nothing runs)."""
    slots, likely = ranked_candidates(payload.code, payload.language)
    return {
        "slots": slots,
        "likely": likely,
        "maps": character_maps(payload.code, payload.language),
        # Array simulation: the answer the loops fill before the input they read.
        "computed_first": computed_first(slots["array"], payload.code, payload.language),
    }


def _with_language_hint(message: str, code: str, language: str) -> str:
    """A beginner who left the language on the wrong one sees only C++ or Python errors."""
    if language == "cpp":
        wrong = not re.search(r"#\s*include|\bmain\s*\(", code) and re.search(r"\b(?:print|input)\s*\(|^\s*(?:def|import|from)\s", code, re.MULTILINE)
        other = "Python"
    else:
        wrong = re.search(r"#\s*include|\bint\s+main\s*\(|\bc(?:out|in)\s*(?:<<|>>)", code)
        other = "C++"
    return f"{message} 這段程式看起來是 {other}，語言是不是選錯了？" if wrong else message


@app.post("/api/debug", response_model=DebugResponse)
def debug_code(payload: DebugRequest) -> JSONResponse:
    try:
        result = run_debugger(
            payload.code,
            stdin_text=payload.stdin,
            language=payload.language,
            extra_views=payload.views,
            choice=payload.choice.model_dump() if payload.choice else None,
        )
        # Not left to FastAPI: its serializer refuses values nested about 100 levels deep, which
        # is a linked list of 32 nodes.
        return JSONResponse(vars(DebugResponse(**result)))
    except SourceValidationError as error:
        raise HTTPException(
            status_code=422,
            detail={
                "message": _with_language_hint("The code cannot run.", payload.code, payload.language),
                "issues": [issue.as_dict() for issue in error.issues],
            },
        ) from error
    except ExecutionTimeoutError as error:
        raise HTTPException(status_code=408, detail=str(error)) from error
    except CppCompilationError as error:
        raise HTTPException(
            status_code=422,
            detail={
                "message": _with_language_hint("Compilation failed.", payload.code, payload.language),
                "issues": error.issues or [{"message": str(error), "line": None, "column": None}],
                "output": str(error),
            },
        ) from error
    except CppToolchainError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except WorkerExecutionError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
