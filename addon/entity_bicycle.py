"""Bicycle geometry provider for the shared vehicle operator."""

# For the GPLv3 output exception, see LICENSE.md in the project or release.


class BicycleGeometryMixin:
    """Build bicycle geometry through shared two-wheeler mesh utilities."""

    def _get_bicycle_vertices_edges_faces(self):
        return self._get_two_wheeler_vertices_edges_faces()
