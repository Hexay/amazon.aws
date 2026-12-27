# This file is part of Ansible
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError

from ansible_collections.amazon.aws.plugins.modules import ec2_dedicated_host

module_name = "ansible_collections.amazon.aws.plugins.modules.ec2_dedicated_host"


@pytest.fixture(name="ansible_module")
def fixture_ansible_module():
    module = MagicMock()
    module.params = {}
    module.exit_json = MagicMock()
    module.fail_json = MagicMock()
    module.fail_json.side_effect = SystemExit(1)
    return module


@pytest.mark.parametrize(
    "dedicated_hosts,expected",
    [
        ([], None),
        (
            [{"host_id": "h-01ca0a554a7f8787b", "mac_os_latest_supported_versions": ["15.3", "14.7.3", "13.7.3"]}],
            {"host_id": "h-01ca0a554a7f8787b", "mac_os_latest_supported_versions": ["15.3", "14.7.3", "13.7.3"]},
        ),
    ],
)
@patch(module_name + ".describe_ec2_dedicated_hosts")
def test_get_ec2_dedicated_host_with_lookup_host_id(
    m_describe_ec2_dedicated_hosts, ansible_module, dedicated_hosts, expected
):
    ansible_module.params = {"host_id": "h-012345", "lookup": "host_id"}
    client = MagicMock()
    m_describe_ec2_dedicated_hosts.return_value = dedicated_hosts

    assert ec2_dedicated_host.get_ec2_dedicated_host(client, ansible_module) == expected
    expected_params = {
        "Filters": [{"Name": "state", "Values": ["available", "under-assessment", "permanent-failure"]}],
        "HostIds": ["h-012345"],
    }
    m_describe_ec2_dedicated_hosts.assert_called_once_with(client, **expected_params)


@pytest.mark.parametrize(
    "dedicated_hosts,expected",
    [
        ([], None),
        ([{"host_id": "host-1"}, {"host_id": "host-2", "Tags": {"foo": "bar"}}], None),
        ([{"host_id": "host-1"}, {"host_id": "host-2", "Tags": {"phase": "test"}}], None),
        (
            [
                {"host_id": "host-1"},
                {"host_id": "host-2", "Tags": {"foo": "bar", "phase": "test", "session": "active"}},
            ],
            None,
        ),
        (
            [{"host_id": "host-1"}, {"host_id": "host-2", "Tags": {"foo": "bar", "phase": "test"}}],
            {"host_id": "host-2", "Tags": {"foo": "bar", "phase": "test"}},
        ),
        (
            [
                {"host_id": "host-1", "Tags": {"foo": "bar", "phase": "test"}},
                {"host_id": "host-2", "Tags": {"foo": "bar", "phase": "test"}},
            ],
            [
                {"host_id": "host-1", "Tags": {"foo": "bar", "phase": "test"}},
                {"host_id": "host-2", "Tags": {"foo": "bar", "phase": "test"}},
            ],
        ),
    ],
)
@patch(module_name + ".boto3_tag_list_to_ansible_dict")
@patch(module_name + ".describe_ec2_dedicated_hosts")
def test_get_ec2_dedicated_host_with_lookup_tag(
    m_describe_ec2_dedicated_hosts, m_boto3_tag_list_to_ansible_dict, ansible_module, dedicated_hosts, expected
):
    ansible_module.params = {"host_id": "h-012345", "lookup": "tag", "tags": {"foo": "bar", "phase": "test"}}
    client = MagicMock()
    m_describe_ec2_dedicated_hosts.return_value = dedicated_hosts
    m_boto3_tag_list_to_ansible_dict.side_effect = lambda x: x

    if expected and isinstance(expected, list) and len(expected) > 1:
        with pytest.raises(SystemExit):
            ec2_dedicated_host.get_ec2_dedicated_host(client, ansible_module)
        ansible_module.fail_json.assert_called_once_with(
            msg=f"Tags provided do not identify a unique dedicated host ({len(expected)} found)."
        )
    else:
        assert ec2_dedicated_host.get_ec2_dedicated_host(client, ansible_module) == expected
    expected_params = {
        "Filters": [{"Name": "state", "Values": ["available", "under-assessment", "permanent-failure"]}],
    }
    m_describe_ec2_dedicated_hosts.assert_called_once_with(client, **expected_params)


HOST_ID = "h-012345"


@pytest.fixture(name="ec2_client")
def fixture_ec2_client():
    client = MagicMock()
    client.get_paginator.return_value.paginate.return_value.build_full_result.return_value = {
        "Hosts": [{"HostId": HOST_ID, "State": "available", "Tags": [{"Key": "foo", "Value": "bar"}]}]
    }
    client.release_hosts.return_value = {"Successful": [HOST_ID], "Unsuccessful": []}
    return client


@pytest.fixture(name="run_absent")
def fixture_run_absent(ansible_module, ec2_client):
    def run(check_mode=False, **params):
        ansible_module.params = {"state": "absent", "host_id": HOST_ID, "lookup": "tag", "tags": None, **params}
        ansible_module.check_mode = check_mode
        ansible_module.client.return_value = ec2_client
        ansible_module.exit_json.side_effect = SystemExit(0)
        ansible_module.fail_json_aws_error.side_effect = SystemExit(1)
        with patch(module_name + ".AnsibleAWSModule", return_value=ansible_module):
            with pytest.raises(SystemExit) as result:
                ec2_dedicated_host.main()
        return result.value.code

    return run


@pytest.mark.parametrize(
    "params",
    [{}, {"tags": {"foo": "bar"}}, {"lookup": "host_id"}, {"lookup": "host_id", "tags": {"foo": "other"}}],
)
def test_release_host(ansible_module, ec2_client, run_absent, params):
    assert run_absent(**params) == 0
    ec2_client.get_paginator.return_value.paginate.assert_called_once_with(HostIds=[HOST_ID])
    ec2_client.release_hosts.assert_called_once_with(HostIds=[HOST_ID])
    result = ansible_module.exit_json.call_args.kwargs
    assert result["changed"] is True
    assert result["host"]["host_id"] == HOST_ID


def test_release_host_check_mode(ansible_module, ec2_client, run_absent):
    assert run_absent(check_mode=True) == 0
    ec2_client.release_hosts.assert_not_called()
    assert ansible_module.exit_json.call_args.kwargs["changed"] is True


@pytest.mark.parametrize("tags", [{"foo": "other"}, {"foo": "bar", "phase": "test"}])
def test_release_host_tags_mismatch(ansible_module, ec2_client, run_absent, tags):
    assert run_absent(tags=tags) == 1
    ec2_client.release_hosts.assert_not_called()
    assert "do not match" in ansible_module.fail_json.call_args.kwargs["msg"]


@pytest.mark.parametrize("state", ["released", "released-permanent-failure"])
def test_release_host_already_released(ansible_module, ec2_client, run_absent, state):
    ec2_client.get_paginator.return_value.paginate.return_value.build_full_result.return_value = {
        "Hosts": [{"HostId": HOST_ID, "State": state}]
    }
    assert run_absent(tags={"foo": "bar"}) == 0
    ec2_client.release_hosts.assert_not_called()
    ansible_module.exit_json.assert_called_once_with(changed=False)


@pytest.mark.parametrize(
    "code, exit_code",
    [("InvalidHostID.NotFound", 0), ("InvalidHostId.NotFound", 0), ("InvalidHostID.Malformed", 1)],
)
def test_release_host_lookup_error(ec2_client, run_absent, code, exit_code):
    ec2_client.get_paginator.return_value.paginate.side_effect = ClientError(
        {"Error": {"Code": code, "Message": "some message"}}, "DescribeHosts"
    )
    assert run_absent() == exit_code
    ec2_client.release_hosts.assert_not_called()


def test_release_host_refused(ansible_module, ec2_client, run_absent):
    error = {"Code": "Client.InvalidHost.Occupied", "Message": "occupied"}
    ec2_client.release_hosts.return_value = {
        "Successful": [],
        "Unsuccessful": [{"ResourceId": HOST_ID, "Error": error}],
    }
    assert run_absent() == 1
    message = ansible_module.fail_json_aws_error.call_args.args[0].message
    assert message == f"Failed to release dedicated host '{HOST_ID}': occupied (Client.InvalidHost.Occupied)"
