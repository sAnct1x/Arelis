"""Data models and particle helpers for the live solar-system scene."""

from __future__ import annotations

from dataclasses import dataclass

from arelis.physics.engine import Particle

TRAIL_MAX = 240


@dataclass
class BodyView:
    name: str
    kind: str
    tracer: bool
    x: float
    y: float
    z: float
    vx: float
    vy: float
    vz: float
    radius: float
    mass: float
    parent: str | None


@dataclass
class OverlayFlags:
    """Sketch overlays. Not a spacecraft. Spoken solar toggle flags match these."""

    show_gravity: bool = False
    show_magnetic: bool = False
    show_wind: bool = False
    show_grid: bool = False


def particle_to_view(p: Particle) -> BodyView:
    """Convert an engine Particle into an immutable-style BodyView snapshot."""
    return BodyView(
        name=p.name,
        kind=p.kind,
        tracer=p.tracer,
        x=p.x,
        y=p.y,
        z=p.z,
        vx=p.vx,
        vy=p.vy,
        vz=p.vz,
        radius=p.radius,
        mass=p.mass,
        parent=p.parent,
    )


def clone_particles(particles: list[Particle]) -> list[Particle]:
    """Deep-copy Particle objects so IAS15 state mutation stays isolated."""
    return [
        Particle(
            name=p.name,
            mass=p.mass,
            radius=p.radius,
            x=p.x,
            y=p.y,
            z=p.z,
            vx=p.vx,
            vy=p.vy,
            vz=p.vz,
            massive=p.massive,
            tracer=p.tracer,
            kind=p.kind,
            parent=p.parent,
        )
        for p in particles
    ]
