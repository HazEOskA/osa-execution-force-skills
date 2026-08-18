"""Runtime v2 capability executors.

``registry/capability_backing.v1.yaml`` separates a *declared* tool from a
*backed* one. This package is where backing actually lives for capabilities
that mutate or observe the world outside the mission graph.

It deliberately does not import ``app.runtime_v2.engine``: the engine resolves
executors from here, so the dependency runs one way only.
"""

from __future__ import annotations
