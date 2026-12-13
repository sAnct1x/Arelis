"""Overseer frame math: LOD buckets, draw budget, entry Bezier, timeline (re-export facade).

Numbers follow Iris pass 5. Used by the Qt Quick 3D view and by tests.
No GPU claims; this only counts instances against exported mesh totals.
"""

from __future__ import annotations

from arelis.ui import overseer_curves as _overseer_curves  # noqa: F401
from arelis.ui.overseer_bridge import (
    _SNAPSHOT_HTTP_CLIENT as _SNAPSHOT_HTTP_CLIENT,
)
from arelis.ui.overseer_bridge import (
    _snapshot_http_client as _snapshot_http_client,
)
from arelis.ui.overseer_bridge import (
    coerce_hud_payload as coerce_hud_payload,
)
from arelis.ui.overseer_bridge import (
    command_status as command_status,
)
from arelis.ui.overseer_bridge import (
    fetch_snapshot as fetch_snapshot,
)
from arelis.ui.overseer_bridge import (
    post_overseer as post_overseer,
)
from arelis.ui.overseer_bridge import (
    resolve_hud_command as resolve_hud_command,
)
from arelis.ui.overseer_camera import (
    _PITCH_MARKS as _PITCH_MARKS,
)
from arelis.ui.overseer_camera import (
    CLOSE_BAND as CLOSE_BAND,
)
from arelis.ui.overseer_camera import (
    CLOSE_DISTANCE as CLOSE_DISTANCE,
)
from arelis.ui.overseer_camera import (
    CORE_FOCUS_BASE_DISTANCE as CORE_FOCUS_BASE_DISTANCE,
)
from arelis.ui.overseer_camera import (
    CORE_FOCUS_MAX_DISTANCE as CORE_FOCUS_MAX_DISTANCE,
)
from arelis.ui.overseer_camera import (
    CORE_FOCUS_MIN_DISTANCE as CORE_FOCUS_MIN_DISTANCE,
)
from arelis.ui.overseer_camera import (
    CORE_FOCUS_PITCH as CORE_FOCUS_PITCH,
)
from arelis.ui.overseer_camera import (
    DEFAULT_CAMERA_DISTANCE as DEFAULT_CAMERA_DISTANCE,
)
from arelis.ui.overseer_camera import (
    DOCK_GAP as DOCK_GAP,
)
from arelis.ui.overseer_camera import (
    DOCK_WIDTH as DOCK_WIDTH,
)
from arelis.ui.overseer_camera import (
    HIVE_TARGET as HIVE_TARGET,
)
from arelis.ui.overseer_camera import (
    HUD_DISPATCH_H as HUD_DISPATCH_H,
)
from arelis.ui.overseer_camera import (
    HUD_HEADER_H as HUD_HEADER_H,
)
from arelis.ui.overseer_camera import (
    MID_DISTANCE as MID_DISTANCE,
)
from arelis.ui.overseer_camera import (
    ORB_CENTRE as ORB_CENTRE,
)
from arelis.ui.overseer_camera import (
    OVERVIEW_PITCH_DEG as OVERVIEW_PITCH_DEG,
)
from arelis.ui.overseer_camera import (
    PITCH_CLOSE_DEG as PITCH_CLOSE_DEG,
)
from arelis.ui.overseer_camera import (
    PITCH_MID_DEG as PITCH_MID_DEG,
)
from arelis.ui.overseer_camera import (
    PITCH_WIDE_DEG as PITCH_WIDE_DEG,
)
from arelis.ui.overseer_camera import (
    RUBBER as RUBBER,
)
from arelis.ui.overseer_camera import (
    WIDE_DISTANCE as WIDE_DISTANCE,
)
from arelis.ui.overseer_camera import (
    ZOOM_EASE_NOTCHES as ZOOM_EASE_NOTCHES,
)
from arelis.ui.overseer_camera import (
    ZOOM_MAX as ZOOM_MAX,
)
from arelis.ui.overseer_camera import (
    ZOOM_MIN as ZOOM_MIN,
)
from arelis.ui.overseer_camera import (
    ZOOM_NOTCH as ZOOM_NOTCH,
)
from arelis.ui.overseer_camera import (
    _free_viewport_edges as _free_viewport_edges,
)
from arelis.ui.overseer_camera import (
    camera_evidence as camera_evidence,
)
from arelis.ui.overseer_camera import (
    camera_eye as camera_eye,
)
from arelis.ui.overseer_camera import (
    core_focus_distance as core_focus_distance,
)
from arelis.ui.overseer_camera import (
    cursor_dolly as cursor_dolly,
)
from arelis.ui.overseer_camera import (
    focus_framing as focus_framing,
)
from arelis.ui.overseer_camera import (
    framing_name as framing_name,
)
from arelis.ui.overseer_camera import (
    free_viewport_center as free_viewport_center,
)
from arelis.ui.overseer_camera import (
    free_viewport_shift as free_viewport_shift,
)
from arelis.ui.overseer_camera import (
    hud_mask_rects as hud_mask_rects,
)
from arelis.ui.overseer_camera import (
    lens_shift_offset as lens_shift_offset,
)
from arelis.ui.overseer_camera import (
    pitch_deg as pitch_deg,
)
from arelis.ui.overseer_camera import (
    point_in_rects as point_in_rects,
)
from arelis.ui.overseer_camera import (
    project_world_to_viewport as project_world_to_viewport,
)
from arelis.ui.overseer_camera import (
    rubber_band as rubber_band,
)
from arelis.ui.overseer_camera import (
    settle_distance as settle_distance,
)
from arelis.ui.overseer_camera import (
    unit_camera_distance as unit_camera_distance,
)
from arelis.ui.overseer_camera import (
    unit_has_geometry as unit_has_geometry,
)
from arelis.ui.overseer_camera import (
    unit_view_pos as unit_view_pos,
)
from arelis.ui.overseer_camera import (
    wheel_step as wheel_step,
)
from arelis.ui.overseer_camera import (
    zoom_pose as zoom_pose,
)
from arelis.ui.overseer_camera import (
    zoom_t as zoom_t,
)
from arelis.ui.overseer_conduits import (
    CONDUIT_ACTIVE_STATES as CONDUIT_ACTIVE_STATES,
)
from arelis.ui.overseer_conduits import (
    MAX_CONDUIT_INSTANCES as MAX_CONDUIT_INSTANCES,
)
from arelis.ui.overseer_conduits import (
    NODE_KIND_COLOR as NODE_KIND_COLOR,
)
from arelis.ui.overseer_conduits import (
    build_conduits as build_conduits,
)
from arelis.ui.overseer_conduits import (
    conduit_position_3d as conduit_position_3d,
)
from arelis.ui.overseer_frame import (
    _ORBIT_MOTION as _ORBIT_MOTION,
)
from arelis.ui.overseer_frame import (
    _span as _span,
)
from arelis.ui.overseer_frame import (
    assign_lods as assign_lods,
)
from arelis.ui.overseer_frame import (
    assigned_tris as assigned_tris,
)
from arelis.ui.overseer_frame import (
    bezier as bezier,
)
from arelis.ui.overseer_frame import (
    bucket_key as bucket_key,
)
from arelis.ui.overseer_frame import (
    budget_from_buckets as budget_from_buckets,
)
from arelis.ui.overseer_frame import (
    build_buckets as build_buckets,
)
from arelis.ui.overseer_frame import (
    build_frame as build_frame,
)
from arelis.ui.overseer_frame import (
    enforce_budget as enforce_budget,
)
from arelis.ui.overseer_frame import (
    entry_timeline as entry_timeline,
)
from arelis.ui.overseer_frame import (
    in_out_sine as in_out_sine,
)
from arelis.ui.overseer_frame import (
    out_cubic as out_cubic,
)
from arelis.ui.overseer_frame import (
    part_tris as part_tris,
)
from arelis.ui.overseer_frame import (
    particle_paths as particle_paths,
)
from arelis.ui.overseer_frame import (
    particle_position as particle_position,
)
from arelis.ui.overseer_frame import (
    scene_key as scene_key,
)
from arelis.ui.overseer_hud import (
    _INSPECTOR_LIVE_FIELDS as _INSPECTOR_LIVE_FIELDS,
)
from arelis.ui.overseer_hud import (
    _OK_TAIL as _OK_TAIL,
)
from arelis.ui.overseer_hud import (
    _PACK_RUN as _PACK_RUN,
)
from arelis.ui.overseer_hud import (
    _PACK_TAG as _PACK_TAG,
)
from arelis.ui.overseer_hud import (
    _THREAT_LEVELS as _THREAT_LEVELS,
)
from arelis.ui.overseer_hud import (
    CASTE_ROLE as CASTE_ROLE,
)
from arelis.ui.overseer_hud import (
    INSPECTOR_COLLAPSE_T as INSPECTOR_COLLAPSE_T,
)
from arelis.ui.overseer_hud import (
    LIST_POOL as LIST_POOL,
)
from arelis.ui.overseer_hud import (
    LIST_ROW_PX as LIST_ROW_PX,
)
from arelis.ui.overseer_hud import (
    LOG_FILTERS as LOG_FILTERS,
)
from arelis.ui.overseer_hud import (
    MISSION_MODES as MISSION_MODES,
)
from arelis.ui.overseer_hud import (
    REPLAY_TICK_CAP as REPLAY_TICK_CAP,
)
from arelis.ui.overseer_hud import (
    REPLAY_WINDOW_S as REPLAY_WINDOW_S,
)
from arelis.ui.overseer_hud import (
    UNAVAILABLE as UNAVAILABLE,
)
from arelis.ui.overseer_hud import (
    LogSession as LogSession,
)
from arelis.ui.overseer_hud import (
    _caste_capabilities as _caste_capabilities,
)
from arelis.ui.overseer_hud import (
    _inspector_field_value as _inspector_field_value,
)
from arelis.ui.overseer_hud import (
    _inspector_recent as _inspector_recent,
)
from arelis.ui.overseer_hud import (
    _is_active as _is_active,
)
from arelis.ui.overseer_hud import (
    _log_matches as _log_matches,
)
from arelis.ui.overseer_hud import (
    _pack_name as _pack_name,
)
from arelis.ui.overseer_hud import (
    _raw_log_line as _raw_log_line,
)
from arelis.ui.overseer_hud import (
    _session_rows as _session_rows,
)
from arelis.ui.overseer_hud import (
    _unit_warrant as _unit_warrant,
)
from arelis.ui.overseer_hud import (
    build_hud as build_hud,
)
from arelis.ui.overseer_hud import (
    empty_task_label as empty_task_label,
)
from arelis.ui.overseer_hud import (
    filter_logs as filter_logs,
)
from arelis.ui.overseer_hud import (
    filter_swarm_units as filter_swarm_units,
)
from arelis.ui.overseer_hud import (
    group_units as group_units,
)
from arelis.ui.overseer_hud import (
    inspector_card as inspector_card,
)
from arelis.ui.overseer_hud import (
    inspector_collapsed as inspector_collapsed,
)
from arelis.ui.overseer_hud import (
    last_event as last_event,
)
from arelis.ui.overseer_hud import (
    pill_counts as pill_counts,
)
from arelis.ui.overseer_hud import (
    plain_log_message as plain_log_message,
)
from arelis.ui.overseer_hud import (
    replay_kind as replay_kind,
)
from arelis.ui.overseer_hud import (
    swarm_rows as swarm_rows,
)
from arelis.ui.overseer_hud import (
    task_origin as task_origin,
)
from arelis.ui.overseer_hud import (
    virtual_window as virtual_window,
)
from arelis.ui.overseer_sources import (
    _BEARING_SEP as _BEARING_SEP,
)
from arelis.ui.overseer_sources import (
    _FETCH_VERBS as _FETCH_VERBS,
)
from arelis.ui.overseer_sources import (
    _LOCAL_RE as _LOCAL_RE,
)
from arelis.ui.overseer_sources import (
    _PORT_BEARINGS as _PORT_BEARINGS,
)
from arelis.ui.overseer_sources import (
    _SOURCE_PALETTE as _SOURCE_PALETTE,
)
from arelis.ui.overseer_sources import (
    _TOOL_RE as _TOOL_RE,
)
from arelis.ui.overseer_sources import (
    _URL_RE as _URL_RE,
)
from arelis.ui.overseer_sources import (
    GLYPH_CAP as GLYPH_CAP,
)
from arelis.ui.overseer_sources import (
    GLYPH_LANE_MAX as GLYPH_LANE_MAX,
)
from arelis.ui.overseer_sources import (
    GLYPH_TRAIL_LIFE_S as GLYPH_TRAIL_LIFE_S,
)
from arelis.ui.overseer_sources import (
    GLYPH_TRAIL_MAX as GLYPH_TRAIL_MAX,
)
from arelis.ui.overseer_sources import (
    HARVEST_SOURCE_EDGE_R as HARVEST_SOURCE_EDGE_R,
)
from arelis.ui.overseer_sources import (
    HARVEST_SOURCE_IDS as HARVEST_SOURCE_IDS,
)
from arelis.ui.overseer_sources import (
    HARVEST_SOURCE_PRESETS as HARVEST_SOURCE_PRESETS,
)
from arelis.ui.overseer_sources import (
    HARVEST_SOURCES as HARVEST_SOURCES,
)
from arelis.ui.overseer_sources import (
    _alias_host as _alias_host,
)
from arelis.ui.overseer_sources import (
    _ascii_glyphs as _ascii_glyphs,
)
from arelis.ui.overseer_sources import (
    _clamp_conduit_coord as _clamp_conduit_coord,
)
from arelis.ui.overseer_sources import (
    _display_host as _display_host,
)
from arelis.ui.overseer_sources import (
    _identity_from_text as _identity_from_text,
)
from arelis.ui.overseer_sources import (
    _identity_from_url as _identity_from_url,
)
from arelis.ui.overseer_sources import (
    _max_gates as _max_gates,
)
from arelis.ui.overseer_sources import (
    _receipt_epoch as _receipt_epoch,
)
from arelis.ui.overseer_sources import (
    active_harvest_sources as active_harvest_sources,
)
from arelis.ui.overseer_sources import (
    build_glyph_trails as build_glyph_trails,
)
from arelis.ui.overseer_sources import (
    build_harvest_source_conduits as build_harvest_source_conduits,
)
from arelis.ui.overseer_sources import (
    build_source_nodes as build_source_nodes,
)
from arelis.ui.overseer_sources import (
    harvest_source_bearing as harvest_source_bearing,
)
from arelis.ui.overseer_sources import (
    harvest_source_color as harvest_source_color,
)
from arelis.ui.overseer_sources import (
    harvest_source_identity as harvest_source_identity,
)
from arelis.ui.overseer_sources import (
    harvest_source_label as harvest_source_label,
)
from arelis.ui.overseer_sources import (
    harvest_source_record as harvest_source_record,
)
from arelis.ui.overseer_sources import (
    harvest_target_of as harvest_target_of,
)
from arelis.ui.overseer_sources import (
    normalize_harvest_source as normalize_harvest_source,
)
from arelis.ui.overseer_sources import (
    orb_result_titles as orb_result_titles,
)
from arelis.ui.overseer_sources import (
    orb_state as orb_state,
)
from arelis.ui.overseer_sources import (
    select_harvest_sources as select_harvest_sources,
)
from arelis.ui.overseer_sources import (
    source_open_counts as source_open_counts,
)
from arelis.ui.overseer_sources import (
    source_world_pos as source_world_pos,
)
from arelis.ui.overseer_units import (
    ACTIVITY_FULL_REQUESTS as ACTIVITY_FULL_REQUESTS,
)
from arelis.ui.overseer_units import (
    BAND_OF_CASTE as BAND_OF_CASTE,
)
from arelis.ui.overseer_units import (
    BAND_SPEC as BAND_SPEC,
)
from arelis.ui.overseer_units import (
    CASTE_COLOR as CASTE_COLOR,
)
from arelis.ui.overseer_units import (
    CASTE_MIX as CASTE_MIX,
)
from arelis.ui.overseer_units import (
    CASTES as CASTES,
)
from arelis.ui.overseer_units import (
    EXTRA_CASTE_COLOR as EXTRA_CASTE_COLOR,
)
from arelis.ui.overseer_units import (
    EYE_FETCHING as EYE_FETCHING,
)
from arelis.ui.overseer_units import (
    EYE_THREAT as EYE_THREAT,
)
from arelis.ui.overseer_units import (
    FOV_DEG as FOV_DEG,
)
from arelis.ui.overseer_units import (
    HYST as HYST,
)
from arelis.ui.overseer_units import (
    LENS_COLOR as LENS_COLOR,
)
from arelis.ui.overseer_units import (
    LOD0_PX as LOD0_PX,
)
from arelis.ui.overseer_units import (
    LOD1_PX as LOD1_PX,
)
from arelis.ui.overseer_units import (
    MAX_OVERSEER_UNITS as MAX_OVERSEER_UNITS,
)
from arelis.ui.overseer_units import (
    MAX_REACH_PAIRS as MAX_REACH_PAIRS,
)
from arelis.ui.overseer_units import (
    MAX_TRIS as MAX_TRIS,
)
from arelis.ui.overseer_units import (
    MAX_UNIT_DRAW as MAX_UNIT_DRAW,
)
from arelis.ui.overseer_units import (
    MOTE_FRACTION as MOTE_FRACTION,
)
from arelis.ui.overseer_units import (
    OPEN_FETCH_STATUSES as OPEN_FETCH_STATUSES,
)
from arelis.ui.overseer_units import (
    PARTICLE_BUDGET as PARTICLE_BUDGET,
)
from arelis.ui.overseer_units import (
    PARTS as PARTS,
)
from arelis.ui.overseer_units import (
    PERIMETER_MARGIN as PERIMETER_MARGIN,
)
from arelis.ui.overseer_units import (
    PERIMETER_MIN as PERIMETER_MIN,
)
from arelis.ui.overseer_units import (
    SCENE_FIXED_DRAW as SCENE_FIXED_DRAW,
)
from arelis.ui.overseer_units import (
    SOURCE_PAST_PERIMETER as SOURCE_PAST_PERIMETER,
)
from arelis.ui.overseer_units import (
    SWARM_RINGS as SWARM_RINGS,
)
from arelis.ui.overseer_units import (
    TRIPWIRE_LAP_S as TRIPWIRE_LAP_S,
)
from arelis.ui.overseer_units import (
    TRIPWIRE_Y as TRIPWIRE_Y,
)
from arelis.ui.overseer_units import (
    UNIT_MESH_SCALE as UNIT_MESH_SCALE,
)
from arelis.ui.overseer_units import (
    UNIT_WORLD_H as UNIT_WORLD_H,
)
from arelis.ui.overseer_units import (
    _orbit as _orbit,
)
from arelis.ui.overseer_units import (
    _patrolling as _patrolling,
)
from arelis.ui.overseer_units import (
    apply_lod_policy as apply_lod_policy,
)
from arelis.ui.overseer_units import (
    apply_tentacle_layout as apply_tentacle_layout,
)
from arelis.ui.overseer_units import (
    asset_dir as asset_dir,
)
from arelis.ui.overseer_units import (
    band_layout as band_layout,
)
from arelis.ui.overseer_units import (
    band_point as band_point,
)
from arelis.ui.overseer_units import (
    choose_lod as choose_lod,
)
from arelis.ui.overseer_units import (
    claw_open as claw_open,
)
from arelis.ui.overseer_units import (
    clustered_swarm as clustered_swarm,
)
from arelis.ui.overseer_units import (
    eye_color as eye_color,
)
from arelis.ui.overseer_units import (
    heading_deg as heading_deg,
)
from arelis.ui.overseer_units import (
    hive_activity as hive_activity,
)
from arelis.ui.overseer_units import (
    layout_swarm as layout_swarm,
)
from arelis.ui.overseer_units import (
    load_mesh_report as load_mesh_report,
)
from arelis.ui.overseer_units import (
    memory_from_last_chat as memory_from_last_chat,
)
from arelis.ui.overseer_units import (
    open_fetch_counts as open_fetch_counts,
)
from arelis.ui.overseer_units import (
    orb_energy as orb_energy,
)
from arelis.ui.overseer_units import (
    place_band_units as place_band_units,
)
from arelis.ui.overseer_units import (
    projected_height_px as projected_height_px,
)
from arelis.ui.overseer_units import (
    snapshot_units as snapshot_units,
)
from arelis.ui.overseer_units import (
    srgb_to_linear as srgb_to_linear,
)
from arelis.ui.overseer_units import (
    tentacle_speed as tentacle_speed,
)
from arelis.ui.overseer_units import (
    threat_is_open as threat_is_open,
)
from arelis.ui.overseer_units import (
    tools_running as tools_running,
)
from arelis.ui.overseer_units import (
    unit_engaged as unit_engaged,
)
from arelis.ui.overseer_units import (
    unit_engaged_defense as unit_engaged_defense,
)
from arelis.ui.overseer_units import (
    unit_fetching as unit_fetching,
)
from arelis.ui.overseer_units import (
    validate_overseer_shaders as validate_overseer_shaders,
)
from arelis.ui.overseer_units import (
    validate_shader_text as validate_shader_text,
)
from arelis.ui.overseer_units import (
    view_scale as view_scale,
)
