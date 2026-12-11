"""Jobs built without Software Overcut, for tests that measure cut sizes or count moves.

Software Overcut is on by default: it starts and ends each closed cut 0.1 mm past
its start, which adds 0.1 mm to every measured width and two moves per contour."""

from unittest import mock

from cutline import job


def without_software_overcut(test):
    """Build every job in `test` with Software Overcut off unless the test asks for it."""
    real = job.build

    def build(*args, blade_options=None, **kwargs):
        return real(*args, blade_options={"software_overcut": False, **(blade_options or {})}, **kwargs)

    patcher = mock.patch.object(job, "build", build)
    patcher.start()
    test.addCleanup(patcher.stop)
