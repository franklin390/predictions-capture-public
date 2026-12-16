"""Read-only API + dashboard (roadmap step 5).

Serves the captured/detected/evidence data straight from Postgres — no caching
layer, because the data volume doesn't justify one yet (docs/project-context.md). Built on
the stdlib WSGI interface so it carries no framework dependency; front it with a
real WSGI server (waitress/gunicorn) if load ever warrants, or run the bundled
wsgiref server (run_api.py) for low volume.

This is where auth, billing, and multi-tenancy for paying operator customers
would eventually live. None of that is built — the only guard here is an
optional shared API key (see app.py), a deliberate placeholder, not the real
tenant-aware authorization layer.
"""
