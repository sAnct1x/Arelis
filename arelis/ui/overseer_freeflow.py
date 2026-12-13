"""Pass F free-flow sim: caste steering, ORCA velocity avoidance, 0.25 s smoothing.

Iris SPEC.md section 3, with section 3.2 in place of the reference sim's hard
position projection. Scene space is +Y up, metres. Bearing theta maps to
(R cos theta, y, -R sin theta).
"""

from __future__ import annotations

from arelis.ui.overseer_freeflow_model import (
    A_INSIDE as A_INSIDE,
)
from arelis.ui.overseer_freeflow_model import (
    BAR_A as BAR_A,
)
from arelis.ui.overseer_freeflow_model import (
    BAR_C as BAR_C,
)
from arelis.ui.overseer_freeflow_model import (
    BAR_H as BAR_H,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_D as CAM_D,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_FPX as CAM_FPX,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_FWD as CAM_FWD,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_PITCH as CAM_PITCH,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_POS as CAM_POS,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_RIGHT as CAM_RIGHT,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_TARGET as CAM_TARGET,
)
from arelis.ui.overseer_freeflow_model import (
    CAM_UP as CAM_UP,
)
from arelis.ui.overseer_freeflow_model import (
    CAP_R as CAP_R,
)
from arelis.ui.overseer_freeflow_model import (
    CAP_RS as CAP_RS,
)
from arelis.ui.overseer_freeflow_model import (
    CAP_T as CAP_T,
)
from arelis.ui.overseer_freeflow_model import (
    CAP_X as CAP_X,
)
from arelis.ui.overseer_freeflow_model import (
    CASTE_IDS as CASTE_IDS,
)
from arelis.ui.overseer_freeflow_model import (
    CASTES as CASTES,
)
from arelis.ui.overseer_freeflow_model import (
    COLLAR_X as COLLAR_X,
)
from arelis.ui.overseer_freeflow_model import (
    CONTACT_ITERS as CONTACT_ITERS,
)
from arelis.ui.overseer_freeflow_model import (
    CONTACT_SLOP as CONTACT_SLOP,
)
from arelis.ui.overseer_freeflow_model import (
    DENSITY_SWITCH as DENSITY_SWITCH,
)
from arelis.ui.overseer_freeflow_model import (
    DT as DT,
)
from arelis.ui.overseer_freeflow_model import (
    FIELD_MAX as FIELD_MAX,
)
from arelis.ui.overseer_freeflow_model import (
    GAP_CAP as GAP_CAP,
)
from arelis.ui.overseer_freeflow_model import (
    GATE_R_AP as GATE_R_AP,
)
from arelis.ui.overseer_freeflow_model import (
    HEAD_L as HEAD_L,
)
from arelis.ui.overseer_freeflow_model import (
    HEAD_MAX_MUL as HEAD_MAX_MUL,
)
from arelis.ui.overseer_freeflow_model import (
    HEAD_MIN_PX as HEAD_MIN_PX,
)
from arelis.ui.overseer_freeflow_model import (
    HUD_DISPATCH_H as HUD_DISPATCH_H,
)
from arelis.ui.overseer_freeflow_model import (
    HUD_MARGIN_Y as HUD_MARGIN_Y,
)
from arelis.ui.overseer_freeflow_model import (
    HUD_VIEW_H as HUD_VIEW_H,
)
from arelis.ui.overseer_freeflow_model import (
    HUD_VIEW_W as HUD_VIEW_W,
)
from arelis.ui.overseer_freeflow_model import (
    HUD_Y_LIM as HUD_Y_LIM,
)
from arelis.ui.overseer_freeflow_model import (
    KMIN as KMIN,
)
from arelis.ui.overseer_freeflow_model import (
    LANE_GAP as LANE_GAP,
)
from arelis.ui.overseer_freeflow_model import (
    LANE_OFF as LANE_OFF,
)
from arelis.ui.overseer_freeflow_model import (
    MAX_GATES as MAX_GATES,
)
from arelis.ui.overseer_freeflow_model import (
    ORB as ORB,
)
from arelis.ui.overseer_freeflow_model import (
    ORB_KEEP as ORB_KEEP,
)
from arelis.ui.overseer_freeflow_model import (
    PACK_HIGH as PACK_HIGH,
)
from arelis.ui.overseer_freeflow_model import (
    PACK_LOW as PACK_LOW,
)
from arelis.ui.overseer_freeflow_model import (
    PASS_START as PASS_START,
)
from arelis.ui.overseer_freeflow_model import (
    PERIM as PERIM,
)
from arelis.ui.overseer_freeflow_model import (
    PICKET_OFF as PICKET_OFF,
)
from arelis.ui.overseer_freeflow_model import (
    PICKET_OUT as PICKET_OUT,
)
from arelis.ui.overseer_freeflow_model import (
    PORT_BEARINGS as PORT_BEARINGS,
)
from arelis.ui.overseer_freeflow_model import (
    PORTS as PORTS,
)
from arelis.ui.overseer_freeflow_model import (
    SAN_LEASH as SAN_LEASH,
)
from arelis.ui.overseer_freeflow_model import (
    SAN_MASS as SAN_MASS,
)
from arelis.ui.overseer_freeflow_model import (
    SAN_RHOME as SAN_RHOME,
)
from arelis.ui.overseer_freeflow_model import (
    SAN_RMAX as SAN_RMAX,
)
from arelis.ui.overseer_freeflow_model import (
    SAN_SCAN as SAN_SCAN,
)
from arelis.ui.overseer_freeflow_model import (
    SCALE_K as SCALE_K,
)
from arelis.ui.overseer_freeflow_model import (
    SOURCES as SOURCES,
)
from arelis.ui.overseer_freeflow_model import (
    SRC_R as SRC_R,
)
from arelis.ui.overseer_freeflow_model import (
    TENT_BEND_MAX as TENT_BEND_MAX,
)
from arelis.ui.overseer_freeflow_model import (
    TENT_RELAX as TENT_RELAX,
)
from arelis.ui.overseer_freeflow_model import (
    TENT_SPEED as TENT_SPEED,
)
from arelis.ui.overseer_freeflow_model import (
    YAW_BIAS as YAW_BIAS,
)
from arelis.ui.overseer_freeflow_model import (
    YAW_JIT as YAW_JIT,
)
from arelis.ui.overseer_freeflow_model import (
    G as G,
)
from arelis.ui.overseer_freeflow_model import (
    Gate as Gate,
)
from arelis.ui.overseer_freeflow_model import (
    bearing_pt as bearing_pt,
)
from arelis.ui.overseer_freeflow_model import (
    cap_pairs as cap_pairs,
)
from arelis.ui.overseer_freeflow_model import (
    cap_sample_gaps as cap_sample_gaps,
)
from arelis.ui.overseer_freeflow_model import (
    field_edge_points as field_edge_points,
)
from arelis.ui.overseer_freeflow_model import (
    field_max as field_max,
)
from arelis.ui.overseer_freeflow_model import (
    flow as flow,
)
from arelis.ui.overseer_freeflow_model import (
    footprint as footprint,
)
from arelis.ui.overseer_freeflow_model import (
    h as h,
)
from arelis.ui.overseer_freeflow_model import (
    head_scale as head_scale,
)
from arelis.ui.overseer_freeflow_model import (
    inside_cap as inside_cap,
)
from arelis.ui.overseer_freeflow_model import (
    pack_for as pack_for,
)
from arelis.ui.overseer_freeflow_model import (
    screen_axis as screen_axis,
)
from arelis.ui.overseer_freeflow_session import (
    FIXTURE as FIXTURE,
)
from arelis.ui.overseer_freeflow_session import (
    FreeflowSession as FreeflowSession,
)
from arelis.ui.overseer_freeflow_session import (
    app_fixture as app_fixture,
)
from arelis.ui.overseer_freeflow_session import (
    build_links as build_links,
)
from arelis.ui.overseer_freeflow_session import (
    jitter_shares as jitter_shares,
)
from arelis.ui.overseer_freeflow_session import (
    layout_static as layout_static,
)
from arelis.ui.overseer_freeflow_session import (
    memory_mote_points as memory_mote_points,
)
from arelis.ui.overseer_freeflow_session import (
    resolve_egress_muted as resolve_egress_muted,
)
from arelis.ui.overseer_freeflow_session import (
    scenario as scenario,
)
from arelis.ui.overseer_freeflow_session import (
    tool_spark_pose as tool_spark_pose,
)
from arelis.ui.overseer_freeflow_sim import Sim as Sim
from arelis.ui.overseer_orca import (
    ORCA_NBR_DIST as ORCA_NBR_DIST,
)
from arelis.ui.overseer_orca import (
    ORCA_TAU as ORCA_TAU,
)
from arelis.ui.overseer_orca import (
    PROJ_MAX_MOVE as PROJ_MAX_MOVE,
)
from arelis.ui.overseer_orca import (
    PROJ_MAX_PASSES as PROJ_MAX_PASSES,
)
from arelis.ui.overseer_orca import (
    OrcaPairSolver as OrcaPairSolver,
)
from arelis.ui.overseer_orca import (
    Smoother as Smoother,
)
from arelis.ui.overseer_orca import (
    orca_step as orca_step,
)

if __name__ == "__main__":
    import os
    import pickle
    import sys
    import time

    name = sys.argv[1] if len(sys.argv) > 1 else "hero80"
    t_end = float(sys.argv[2]) if len(sys.argv) > 2 else 46.0
    fx = None if name == "hero80" else app_fixture(int(name[1:]))
    t0 = time.time()
    sim, rec = scenario(T_END=t_end, fixture=fx, threat=(name == "hero80"))
    dt_wall = time.time() - t0
    print(
        f"sim {dt_wall:.1f} s wall for {sim.t:.1f} s sim, "
        f"{len(rec['t'])} steps, {1000 * dt_wall / len(rec['t']):.2f} ms/step"
    )
    out_dir = os.path.join(os.path.dirname(__file__), "..", "out")
    os.makedirs(out_dir, exist_ok=True)
    suffix = sys.argv[3] if len(sys.argv) > 3 else ""
    out_path = os.path.join(out_dir, f"sim_{name}{suffix}.pkl")
    with open(out_path, "wb") as fh:
        pickle.dump(
            {
                "rec": rec,
                "caste": sim.caste,
                "scale_k": sim.scale_k,
                "cap": sim.cap_inside,
                "gates": {
                    g.id: {
                        "kind": g.kind,
                        "theta": g.theta,
                        "label": g.label,
                        "color": g.color,
                        "sub": g.sub,
                    }
                    for g in sim.gates.values()
                },
                "events": sim.events,
            },
            fh,
        )
