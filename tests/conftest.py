import pytest


@pytest.fixture(autouse=True)
def _background_tasks_inline(settings):
    """Run background work inline in tests so they can assert on its result."""
    settings.BACKGROUND_TASKS_INLINE = True
