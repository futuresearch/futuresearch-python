from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..models.public_task_type import PublicTaskType
from ..models.task_status import TaskStatus
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.task_progress_info import TaskProgressInfo
    from ..models.task_status_response_forecast_consistency_type_0 import TaskStatusResponseForecastConsistencyType0


T = TypeVar("T", bound="TaskStatusResponse")


@_attrs_define
class TaskStatusResponse:
    """
    Attributes:
        task_id (UUID): The task ID
        session_id (UUID): The session this task belongs to
        status (TaskStatus):
        task_type (PublicTaskType):
        created_at (datetime.datetime | None): When the task was created
        updated_at (datetime.datetime | None): When the task was last updated
        progress (None | TaskProgressInfo): Subtask progress counts (available while task is running)
        artifact_id (None | Unset | UUID): Result artifact ID (if the task completed)
        error (None | str | Unset): Error message (if the task failed)
        label (None | str | Unset): Human-readable task label (LLM-generated)
        pool_size (int | None | Unset): User's researcher pool size (concurrent task capacity)
        active_workers (int | None | Unset): Number of semaphore entries currently held by this task
        user_active_workers (int | None | Unset): Total semaphore entries across all of this user's tasks
        forecast_consistency (None | TaskStatusResponseForecastConsistencyType0 | Unset): For forecasts: per-question
            footprint keyed by stringified row index. Indicates how each question was weighed against related forecasts.
        stage (None | str | Unset): What a running task is doing now, when there is something to say. 'revising':
            forecasts are being checked against related forecasts, so rows already returned may still change. Null once the
            task ends; more values may be added.
    """

    task_id: UUID
    session_id: UUID
    status: TaskStatus
    task_type: PublicTaskType
    created_at: datetime.datetime | None
    updated_at: datetime.datetime | None
    progress: None | TaskProgressInfo
    artifact_id: None | Unset | UUID = UNSET
    error: None | str | Unset = UNSET
    label: None | str | Unset = UNSET
    pool_size: int | None | Unset = UNSET
    active_workers: int | None | Unset = UNSET
    user_active_workers: int | None | Unset = UNSET
    forecast_consistency: None | TaskStatusResponseForecastConsistencyType0 | Unset = UNSET
    stage: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.task_progress_info import TaskProgressInfo
        from ..models.task_status_response_forecast_consistency_type_0 import TaskStatusResponseForecastConsistencyType0

        task_id = str(self.task_id)

        session_id = str(self.session_id)

        status = self.status.value

        task_type = self.task_type.value

        created_at: None | str
        if isinstance(self.created_at, datetime.datetime):
            created_at = self.created_at.isoformat()
        else:
            created_at = self.created_at

        updated_at: None | str
        if isinstance(self.updated_at, datetime.datetime):
            updated_at = self.updated_at.isoformat()
        else:
            updated_at = self.updated_at

        progress: dict[str, Any] | None
        if isinstance(self.progress, TaskProgressInfo):
            progress = self.progress.to_dict()
        else:
            progress = self.progress

        artifact_id: None | str | Unset
        if isinstance(self.artifact_id, Unset):
            artifact_id = UNSET
        elif isinstance(self.artifact_id, UUID):
            artifact_id = str(self.artifact_id)
        else:
            artifact_id = self.artifact_id

        error: None | str | Unset
        if isinstance(self.error, Unset):
            error = UNSET
        else:
            error = self.error

        label: None | str | Unset
        if isinstance(self.label, Unset):
            label = UNSET
        else:
            label = self.label

        pool_size: int | None | Unset
        if isinstance(self.pool_size, Unset):
            pool_size = UNSET
        else:
            pool_size = self.pool_size

        active_workers: int | None | Unset
        if isinstance(self.active_workers, Unset):
            active_workers = UNSET
        else:
            active_workers = self.active_workers

        user_active_workers: int | None | Unset
        if isinstance(self.user_active_workers, Unset):
            user_active_workers = UNSET
        else:
            user_active_workers = self.user_active_workers

        forecast_consistency: dict[str, Any] | None | Unset
        if isinstance(self.forecast_consistency, Unset):
            forecast_consistency = UNSET
        elif isinstance(self.forecast_consistency, TaskStatusResponseForecastConsistencyType0):
            forecast_consistency = self.forecast_consistency.to_dict()
        else:
            forecast_consistency = self.forecast_consistency

        stage: None | str | Unset
        if isinstance(self.stage, Unset):
            stage = UNSET
        else:
            stage = self.stage

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "task_id": task_id,
                "session_id": session_id,
                "status": status,
                "task_type": task_type,
                "created_at": created_at,
                "updated_at": updated_at,
                "progress": progress,
            }
        )
        if artifact_id is not UNSET:
            field_dict["artifact_id"] = artifact_id
        if error is not UNSET:
            field_dict["error"] = error
        if label is not UNSET:
            field_dict["label"] = label
        if pool_size is not UNSET:
            field_dict["pool_size"] = pool_size
        if active_workers is not UNSET:
            field_dict["active_workers"] = active_workers
        if user_active_workers is not UNSET:
            field_dict["user_active_workers"] = user_active_workers
        if forecast_consistency is not UNSET:
            field_dict["forecast_consistency"] = forecast_consistency
        if stage is not UNSET:
            field_dict["stage"] = stage

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.task_progress_info import TaskProgressInfo
        from ..models.task_status_response_forecast_consistency_type_0 import TaskStatusResponseForecastConsistencyType0

        d = dict(src_dict)
        task_id = UUID(d.pop("task_id"))

        session_id = UUID(d.pop("session_id"))

        status = TaskStatus(d.pop("status"))

        task_type = PublicTaskType(d.pop("task_type"))

        def _parse_created_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                created_at_type_0 = isoparse(data)

                return created_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        created_at = _parse_created_at(d.pop("created_at"))

        def _parse_updated_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                updated_at_type_0 = isoparse(data)

                return updated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        updated_at = _parse_updated_at(d.pop("updated_at"))

        def _parse_progress(data: object) -> None | TaskProgressInfo:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                progress_type_0 = TaskProgressInfo.from_dict(data)

                return progress_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TaskProgressInfo, data)

        progress = _parse_progress(d.pop("progress"))

        def _parse_artifact_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                artifact_id_type_0 = UUID(data)

                return artifact_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        artifact_id = _parse_artifact_id(d.pop("artifact_id", UNSET))

        def _parse_error(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        error = _parse_error(d.pop("error", UNSET))

        def _parse_label(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        label = _parse_label(d.pop("label", UNSET))

        def _parse_pool_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        pool_size = _parse_pool_size(d.pop("pool_size", UNSET))

        def _parse_active_workers(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        active_workers = _parse_active_workers(d.pop("active_workers", UNSET))

        def _parse_user_active_workers(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        user_active_workers = _parse_user_active_workers(d.pop("user_active_workers", UNSET))

        def _parse_forecast_consistency(data: object) -> None | TaskStatusResponseForecastConsistencyType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                forecast_consistency_type_0 = TaskStatusResponseForecastConsistencyType0.from_dict(data)

                return forecast_consistency_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | TaskStatusResponseForecastConsistencyType0 | Unset, data)

        forecast_consistency = _parse_forecast_consistency(d.pop("forecast_consistency", UNSET))

        def _parse_stage(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        stage = _parse_stage(d.pop("stage", UNSET))

        task_status_response = cls(
            task_id=task_id,
            session_id=session_id,
            status=status,
            task_type=task_type,
            created_at=created_at,
            updated_at=updated_at,
            progress=progress,
            artifact_id=artifact_id,
            error=error,
            label=label,
            pool_size=pool_size,
            active_workers=active_workers,
            user_active_workers=user_active_workers,
            forecast_consistency=forecast_consistency,
            stage=stage,
        )

        task_status_response.additional_properties = d
        return task_status_response

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
