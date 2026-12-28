from officesentry import extra_data


def told(db, tenant_id, yes=True):
    """Tick that a client has been told about everything this release can keep, or take the tick back."""
    if yes:
        extra_data.told(db, tenant_id, [i.key for i in extra_data.offered(db, tenant_id)], "priya")
    else:
        extra_data.stop(db, tenant_id, "priya")
