from officesentry import extra_data


def told(db, tenant_id, yes=True):
    """Keep everything this release can for a client from now on, or switch it off."""
    if yes:
        extra_data.start(db, tenant_id, "priya")  # when it's off
        extra_data.ensure(db, tenant_id)
    else:
        extra_data.stop(db, tenant_id, "priya")
