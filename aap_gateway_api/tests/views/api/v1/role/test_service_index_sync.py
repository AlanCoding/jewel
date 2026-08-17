"""Tests for service-index sync behavior relevant to AAP-82221 investigation.

Tests the gateway's handling of incoming role assignment sync requests from
the controller, focusing on the permission checks and team validation that
could cause failures.
"""

import pytest
from ansible_base.lib.utils.response import get_relative_url
from ansible_base.rbac.models import DABContentType, DABPermission, RoleDefinition
from django.test.utils import override_settings

from aap_gateway_api.models import Organization, Team, User


@pytest.fixture
def controller_project_ct():
    """Create a content type for controller projects — a remote type at the gateway."""
    org_ct = DABContentType.objects.get_for_model(Organization)
    ct_id = max(DABContentType.objects.values_list("id", flat=True), default=0) + 1
    return DABContentType.objects.create(
        id=ct_id,
        service='awx',
        model='project',
        app_label='awx',
        api_slug='awx.project',
        pk_field_type='integer',
        parent_content_type=org_ct,
    )


@pytest.fixture
def controller_project_rd(controller_project_ct):
    """Role definition for controller projects (e.g., creator role)."""
    perm = DABPermission.objects.create(codename='change_project', content_type=controller_project_ct)
    return RoleDefinition.objects.create_from_permissions(
        name='AWX Project Creator',
        permissions=[perm.api_slug],
        content_type=controller_project_ct,
    )


@pytest.fixture
def org_rd_with_member_org():
    """Role definition with member_organization — like what AWX #16545 created."""
    org_ct = DABContentType.objects.get_for_model(Organization)
    member_perm = DABPermission.objects.get(codename='member_organization')
    view_perm = DABPermission.objects.get(codename='view_organization')
    return RoleDefinition.objects.create_from_permissions(
        name='Org Admin With Member',
        permissions=[member_perm.api_slug, view_perm.api_slug],
        content_type=org_ct,
    )


@pytest.mark.django_db
def test_service_index_remote_project_assignment_with_enforce_false(admin_api_client, controller_project_rd):
    """At the gateway, ENFORCE_REMOTE_OBJECT_PERMISSIONS=False.  The service-index
    assign endpoint should accept a creator role assignment for a remote project
    without checking permissions on the remote object.

    This simulates the give_creator_permissions reverse sync from controller."""
    target_user = User.objects.create(username='project-creator')

    url = get_relative_url('serviceuserassignment-assign')
    data = {
        "role_definition": controller_project_rd.name,
        "user_ansible_id": str(target_user.resource.ansible_id),
        "object_id": "99999",  # remote project ID
    }

    # Gateway default has ENFORCE_REMOTE_OBJECT_PERMISSIONS=False
    response = admin_api_client.post(url, data=data)
    assert response.status_code == 201, response.data


@pytest.mark.django_db
def test_team_assignment_with_member_org_rejected_pre_fix(admin_api_client, org_rd_with_member_org):
    """Before jewel #193, gateway has ALLOW_TEAM_ORG_MEMBER=False (the DAB
    default).  If AWX #16545 adds member_organization to a role definition
    and that role is assigned to a team, the gateway rejects it with 400.

    This is the root cause of AAP-85471."""
    org = Organization.objects.create(name='test-org-member-check')
    team = Team.objects.create(name='test-team-member-check', organization=org)

    url = get_relative_url('serviceteamassignment-assign')
    data = {
        "role_definition": org_rd_with_member_org.name,
        "team_ansible_id": str(team.resource.ansible_id),
        "object_id": str(org.pk),
    }

    # With our revert of jewel #193, ALLOW_TEAM_ORG_MEMBER is False (DAB default)
    response = admin_api_client.post(url, data=data)
    assert response.status_code == 400, f"Expected 400 (member assignment blocked) but got {response.status_code}: {response.data}"
    assert 'member' in str(response.data).lower()


@pytest.mark.django_db
@override_settings(ANSIBLE_BASE_ALLOW_TEAM_ORG_MEMBER=True)
def test_team_assignment_with_member_org_allowed_post_fix(admin_api_client, org_rd_with_member_org):
    """After jewel #193 sets ALLOW_TEAM_ORG_MEMBER=True, team assignments
    with member_organization succeed."""
    org = Organization.objects.create(name='test-org-member-allowed')
    team = Team.objects.create(name='test-team-member-allowed', organization=org)

    url = get_relative_url('serviceteamassignment-assign')
    data = {
        "role_definition": org_rd_with_member_org.name,
        "team_ansible_id": str(team.resource.ansible_id),
        "object_id": str(org.pk),
    }

    response = admin_api_client.post(url, data=data)
    assert response.status_code == 201, response.data
