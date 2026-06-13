import pytest
from typing import List

from dlt.common.exceptions import TypeErrorWithKnownTypes
from dlt.sources.helpers.rest_client.client import raise_for_status
from dlt.sources.rest_api import (
    rest_api_source,
)
from dlt.sources.rest_api.config_setup import (
    create_response_hooks,
    _handle_response_action,
)
from dlt.sources.rest_api.typing import (
    RESTAPIConfig,
    ResponseAction,
)


def test_create_multiple_response_actions():
    def custom_hook(response, *args, **kwargs):
        return response

    response_actions: List[ResponseAction] = [
        custom_hook,
        {"status_code": 404, "action": "ignore"},
        {"content": "Not found", "action": "ignore"},
        {"status_code": 200, "content": "some text", "action": "ignore"},
    ]
    hooks = create_response_hooks(response_actions)
    assert len(hooks["response"]) == 5

    response_actions_2: List[ResponseAction] = [
        custom_hook,
        {"status_code": 200, "action": custom_hook},
    ]
    hooks_2 = create_response_hooks(response_actions_2)
    assert len(hooks_2["response"]) == 3


def test_response_action_raises_type_error(mocker):
    class C:
        pass

    response = mocker.Mock()
    response.status_code = 200

    with pytest.raises(TypeErrorWithKnownTypes) as e_1:
        _handle_response_action(response, {"status_code": 200, "action": C()})  # type: ignore[arg-type]
    assert e_1.match(
        r"Received invalid value `action\['action'\]=.*` of type `C`\. Valid types are:"
    )

    with pytest.raises(TypeErrorWithKnownTypes) as e_2:
        _handle_response_action(response, {"status_code": 200, "action": 123})  # type: ignore[arg-type]
    assert e_2.match(
        r"Received invalid value `action\['action'\]=.*` of type `int`\. Valid types are:"
    )

    assert ("ignore", None) == _handle_response_action(
        response, {"status_code": 200, "action": "ignore"}
    )
    assert ("foobar", None) == _handle_response_action(
        response, {"status_code": 200, "action": "foobar"}
    )


def test_parses_hooks_from_response_actions(mocker):
    response = mocker.Mock()
    response.status_code = 200

    hook_1 = mocker.Mock()
    hook_2 = mocker.Mock()

    assert (None, [hook_1]) == _handle_response_action(
        response, {"status_code": 200, "action": hook_1}
    )
    assert (None, [hook_1, hook_2]) == _handle_response_action(
        response, {"status_code": 200, "action": [hook_1, hook_2]}
    )


def test_config_validation_for_response_actions(mocker):
    mock_response_hook_1 = mocker.Mock()
    mock_response_hook_2 = mocker.Mock()
    config_1: RESTAPIConfig = {
        "client": {"base_url": "https://api.example.com"},
        "resources": [
            {
                "name": "posts",
                "endpoint": {
                    "response_actions": [
                        {
                            "status_code": 200,
                            "action": mock_response_hook_1,
                        },
                    ],
                },
            },
        ],
    }

    rest_api_source(config_1)

    config_2: RESTAPIConfig = {
        "client": {"base_url": "https://api.example.com"},
        "resources": [
            {
                "name": "posts",
                "endpoint": {
                    "response_actions": [
                        mock_response_hook_1,
                        mock_response_hook_2,
                    ],
                },
            },
        ],
    }

    rest_api_source(config_2)

    config_3: RESTAPIConfig = {
        "client": {"base_url": "https://api.example.com"},
        "resources": [
            {
                "name": "posts",
                "endpoint": {
                    "response_actions": [
                        {
                            "status_code": 200,
                            "action": [mock_response_hook_1, mock_response_hook_2],
                        },
                    ],
                },
            },
        ],
    }

    rest_api_source(config_3)


def test_fallback_raise_for_status_is_last_hook():
    """fallback raise_for_status hook is always appended after all user-defined hooks."""

    def custom_hook(response, *args, **kwargs):
        return response

    response_actions: List[ResponseAction] = [
        custom_hook,
        {"status_code": 404, "action": "ignore"},
        {"status_code": 200, "action": custom_hook},
    ]
    hooks = create_response_hooks(response_actions)
    response_hooks = hooks["response"]

    # 3 user hooks + 1 fallback
    assert len(response_hooks) == 4
    # fallback raise_for_status is always the last hook
    assert response_hooks[-1] is raise_for_status
    # all user-defined hooks come before the fallback
    assert response_hooks[:-1] != [raise_for_status]


def test_ignore_404_does_not_suppress_other_status_codes(mocker):
    """Ignoring 404 must not suppress 500 or 422 — fallback raise_for_status still runs."""
    from dlt.sources.helpers.requests import Response

    hooks = create_response_hooks(
        [{"status_code": 404, "action": "ignore"}]
    )
    response_hooks = hooks["response"]

    # simulate a 500 response — no ignore rule matches, fallback must raise
    response_500 = mocker.Mock(spec=Response)
    response_500.status_code = 500
    response_500.raise_for_status = mocker.Mock(
        side_effect=Exception("500 Server Error")
    )

    with pytest.raises(Exception, match="500 Server Error"):
        for hook in response_hooks:
            hook(response_500)

    # simulate a 422 response — same behavior
    response_422 = mocker.Mock(spec=Response)
    response_422.status_code = 422
    response_422.raise_for_status = mocker.Mock(
        side_effect=Exception("422 Client Error")
    )

    with pytest.raises(Exception, match="422 Client Error"):
        for hook in response_hooks:
            hook(response_422)


def test_ignore_404_skips_fallback_for_matching_response(mocker):
    """When a 404 response matches the ignore rule, fallback raise_for_status is not reached."""
    from dlt.sources.helpers.requests import Response

    hooks = create_response_hooks(
        [{"status_code": 404, "action": "ignore"}]
    )
    response_hooks = hooks["response"]

    response_404 = mocker.Mock(spec=Response)
    response_404.status_code = 404
    response_404.raise_for_status = mocker.Mock(
        side_effect=AssertionError("fallback should not be called for ignored 404")
    )

    # the ignore hook raises IgnoreResponseException internally, which stops the chain
    from dlt.sources.helpers.rest_client.exceptions import IgnoreResponseException

    with pytest.raises(IgnoreResponseException):
        for hook in response_hooks:
            hook(response_404)

    # raise_for_status was never invoked
    response_404.raise_for_status.assert_not_called()

