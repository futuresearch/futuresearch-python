from http import HTTPStatus
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.aggregated_summary_response import AggregatedSummaryResponse
from ...models.error_response import ErrorResponse
from ...models.http_validation_error import HTTPValidationError
from ...types import UNSET, Response, Unset


def _get_kwargs(
    task_id: UUID,
    *,
    cursor: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_cursor: None | str | Unset
    if isinstance(cursor, Unset):
        json_cursor = UNSET
    else:
        json_cursor = cursor
    params["cursor"] = json_cursor

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/tasks/{task_id}/summaries/aggregate".format(
            task_id=quote(str(task_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> AggregatedSummaryResponse | ErrorResponse | HTTPValidationError | None:
    if response.status_code == 200:
        response_200 = AggregatedSummaryResponse.from_dict(response.json())

        return response_200

    if response.status_code == 404:
        response_404 = ErrorResponse.from_dict(response.json())

        return response_404

    if response.status_code == 422:
        response_422 = HTTPValidationError.from_dict(response.json())

        return response_422

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[AggregatedSummaryResponse | ErrorResponse | HTTPValidationError]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    task_id: UUID,
    *,
    client: AuthenticatedClient,
    cursor: None | str | Unset = UNSET,
) -> Response[AggregatedSummaryResponse | ErrorResponse | HTTPValidationError]:
    """Get aggregated progress summary

     Fetch the latest micro-summaries and synthesize them into a single aggregate sentence describing
    overall task activity. Pass a cursor to only aggregate summaries created since the last call.

    Args:
        task_id (UUID):
        cursor (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AggregatedSummaryResponse | ErrorResponse | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        task_id=task_id,
        cursor=cursor,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    task_id: UUID,
    *,
    client: AuthenticatedClient,
    cursor: None | str | Unset = UNSET,
) -> AggregatedSummaryResponse | ErrorResponse | HTTPValidationError | None:
    """Get aggregated progress summary

     Fetch the latest micro-summaries and synthesize them into a single aggregate sentence describing
    overall task activity. Pass a cursor to only aggregate summaries created since the last call.

    Args:
        task_id (UUID):
        cursor (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AggregatedSummaryResponse | ErrorResponse | HTTPValidationError
    """

    return sync_detailed(
        task_id=task_id,
        client=client,
        cursor=cursor,
    ).parsed


async def asyncio_detailed(
    task_id: UUID,
    *,
    client: AuthenticatedClient,
    cursor: None | str | Unset = UNSET,
) -> Response[AggregatedSummaryResponse | ErrorResponse | HTTPValidationError]:
    """Get aggregated progress summary

     Fetch the latest micro-summaries and synthesize them into a single aggregate sentence describing
    overall task activity. Pass a cursor to only aggregate summaries created since the last call.

    Args:
        task_id (UUID):
        cursor (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[AggregatedSummaryResponse | ErrorResponse | HTTPValidationError]
    """

    kwargs = _get_kwargs(
        task_id=task_id,
        cursor=cursor,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    task_id: UUID,
    *,
    client: AuthenticatedClient,
    cursor: None | str | Unset = UNSET,
) -> AggregatedSummaryResponse | ErrorResponse | HTTPValidationError | None:
    """Get aggregated progress summary

     Fetch the latest micro-summaries and synthesize them into a single aggregate sentence describing
    overall task activity. Pass a cursor to only aggregate summaries created since the last call.

    Args:
        task_id (UUID):
        cursor (None | str | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        AggregatedSummaryResponse | ErrorResponse | HTTPValidationError
    """

    return (
        await asyncio_detailed(
            task_id=task_id,
            client=client,
            cursor=cursor,
        )
    ).parsed
