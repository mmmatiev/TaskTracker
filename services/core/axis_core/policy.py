"""Authorization decisions for MVP agent grants."""

SCOPES = {
    "read_project": {"project"},
    "read_task": {"project", "task"},
    "read_terms": {"task"},
    "create_task": {"workspace", "project"},
    "read_busy": {"participant"},
    "propose_reschedule": {"project", "task"},
    "change_due": {"project", "task"},
    "assign_task": {"project", "task"},
}


def allowed(
    grants,
    permission,
    *,
    workspace_id,
    project_id=None,
    task_id=None,
    participant_id=None,
    personal=False,
    assigned=False,
    role=None,
):
    """Apply all matching grants with deny taking precedence over inherited allow."""
    if role not in (None, "viewer", "executor"):
        return False
    if permission == "report_progress":
        return bool(
            role == "executor"
            and assigned
            and task_id
            and allowed(
                grants,
                "read_terms",
                workspace_id=workspace_id,
                project_id=project_id,
                task_id=task_id,
                personal=personal,
            )
        )
    if permission not in SCOPES:
        return False
    ids = {
        "workspace": workspace_id,
        "project": project_id,
        "task": task_id,
        "participant": participant_id,
    }
    if personal and permission not in ("read_terms", "read_busy"):
        return False
    if permission in ("change_due", "assign_task") and not allowed(
        grants, "read_task", workspace_id=workspace_id, project_id=project_id, task_id=task_id
    ):
        return False
    relevant = []
    for grant in grants:
        kind = grant["scope"]["type"]
        scope_id = grant["scope"]["id"]
        perms = {permission}
        if permission == "read_terms":
            perms.add("read_task")
        if (
            kind in SCOPES.get(grant["permission"], set())
            and not (kind == "workspace" and permission == "create_task" and project_id is not None)
            and not (personal and grant["permission"] == "read_task")
            and kind in ids
            and ids[kind] is not None
            and str(ids[kind]) == str(scope_id)
            and grant["permission"] in perms
        ):
            relevant.append(grant)
    if any(g["effect"] == "deny" and g["permission"] == permission for g in relevant):
        return False
    if any(g["effect"] == "allow" and g["permission"] == permission for g in relevant):
        return True
    if permission == "read_terms" and not any(
        g["effect"] == "deny" and g["permission"] == "read_task" for g in relevant
    ):
        if any(g["effect"] == "allow" and g["permission"] == "read_task" for g in relevant):
            return True
    return False
