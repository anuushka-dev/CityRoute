# app/main.py

from contextlib import asynccontextmanager
from time import perf_counter

from fastapi import FastAPI

from app.api.dispatch import router as dispatch_router
from app.api.graph import router as graph_router
from app.api.health import router as health_router
from app.api.matrix import router as matrix_router
from app.api.route import router as route_router
from app.api.vrp import router as vrp_router
from app.config import settings
from app.observability.metrics import metrics_endpoint, metrics_middleware
from app.services.graph_service import load_or_download_graph
from app.utils.logger import get_logger, setup_logging

setup_logging(settings.log_level)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting CityRoute application")

    app.state.started_at = perf_counter()
    logger.info("Loading CityRoute graph")

    graph, graph_stats = load_or_download_graph()

    app.state.graph = graph
    app.state.graph_loaded = graph is not None
    app.state.graph_stats = graph_stats
    app.state.snap_index = None

    # Safe defaults for Phase 2+ observability.
    # These fields should exist even if graph loading or snap index loading fails.
    app.state.graph_stats["snap_index_loaded"] = False
    app.state.graph_stats["snap_index_build_time_ms"] = None
    app.state.graph_stats["snap_index_method"] = None
    app.state.graph_stats["snap_index_import_error"] = None

    if graph is not None:
        from app.utils.snap_index import build_snap_index

        logger.info("Building snap index")

        try:
            snap_index = build_snap_index(graph)

            app.state.snap_index = snap_index
            app.state.graph_stats["snap_index_loaded"] = True
            app.state.graph_stats["snap_index_build_time_ms"] = snap_index.build_time_ms
            app.state.graph_stats["snap_index_method"] = snap_index.method
            app.state.graph_stats["snap_index_import_error"] = snap_index.import_error

            logger.info(
                "Snap index ready | nodes=%s | method=%s | build_time_ms=%s",
                len(snap_index.node_ids),
                snap_index.method,
                snap_index.build_time_ms,
            )

            if snap_index.import_error is not None:
                logger.warning(
                    "BallTree unavailable. Using linear fallback snap index | error=%s",
                    snap_index.import_error,
                )

        except Exception as exc:
            logger.exception("Snap index build failed: %s", exc)
            app.state.snap_index = None
            app.state.graph_stats["snap_index_loaded"] = False
            app.state.graph_stats["snap_index_build_time_ms"] = None
            app.state.graph_stats["snap_index_method"] = None
            app.state.graph_stats["snap_index_import_error"] = repr(exc)

    else:
        logger.warning(
            "Graph not loaded. Route, snap, matrix, VRP, and dispatch-dependent "
            "endpoints will return unavailable responses."
        )

    logger.info("CityRoute startup complete")

    yield

    logger.info("Shutting down CityRoute application")


app = FastAPI(
    title="CityRoute",
    version="0.1.0",
    description="Open-source last-mile delivery routing engine",
    lifespan=lifespan,
)

app.middleware("http")(metrics_middleware)
app.add_api_route("/metrics", metrics_endpoint, methods=["GET"], include_in_schema=False)
app.include_router(health_router, tags=["Health"])
app.include_router(graph_router, tags=["Graph"])
app.include_router(route_router, tags=["Route"])
app.include_router(matrix_router)
app.include_router(vrp_router)
app.include_router(dispatch_router)


@app.get("/")
def root():
    return {
        "status": "ok",
        "service": "cityroute",
        "version": "0.1.0",
        "docs": "/docs",
        "health": "/health",
        "metrics": "/metrics",
        "graph_stats": "/graph/stats",
        "route": "/route",
        "route_compare": "/route/compare",
        "matrix": "/matrix",
        "vrp_greedy": "/vrp/greedy",
        "vrp_compare": "/vrp/compare",
        "vrp_advanced_compare": "/vrp/compare/advanced",
        "dispatch_compare": "/dispatch/compare",
        "phase": "Tier 3 Phase 9 - Hungarian Dispatch Engine",
    }