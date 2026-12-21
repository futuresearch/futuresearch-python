from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast
from uuid import UUID

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.forecast_effort_level import ForecastEffortLevel
from ..models.forecast_operation_forecast_type import ForecastOperationForecastType
from ..models.world_model import WorldModel
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.forecast_operation_input_type_1_item import ForecastOperationInputType1Item
    from ..models.forecast_operation_input_type_2 import ForecastOperationInputType2
    from ..models.forecast_task_config import ForecastTaskConfig


T = TypeVar("T", bound="ForecastOperation")


@_attrs_define
class ForecastOperation:
    """
    Attributes:
        input_ (ForecastOperationInputType2 | list[ForecastOperationInputType1Item] | UUID): The input data as a) the ID
            of an existing artifact, b) a single record in the form of a JSON object, or c) a table of records in the form
            of a list of JSON objects
        task (str): Overall context or instructions for the forecast. Each row in the input should contain the
            question/scenario to forecast.
        forecast_type (ForecastOperationForecastType): Type of the OUTCOME being forecast. 'binary': yes/no probability
            (0-100) for questions like 'Will X happen?'. 'numeric': percentile estimates (p10-p90) for questions like 'What
            will the price/value/count be?'. 'date': date percentile estimates (p10-p90) as YYYY-MM-DD strings for timing
            questions like 'When will X happen?'. 'categorical': one probability per listed outcome + a single rationale,
            for questions like 'Who will win: A, B, C or D?' (requires categories_field). 'thresholded': one probability per
            listed threshold condition + a single rationale, for nested conditions on one outcome like 'oil above $80 / $90
            / $100' or 'launch before 2027 / 2026' (requires thresholds_field). Requires output_field when 'numeric' or
            'date'.
        session_id (None | Unset | UUID): Session ID. If not provided, a new session is auto-created for this task.
        webhook_url (None | str | Unset): Not supported: task webhooks are disabled and any value is rejected. Poll GET
            /tasks/{task_id}/status instead.
        output_field (None | str | Unset): Name of the numeric quantity being forecast (e.g. 'price', 'count'). Required
            when forecast_type is 'numeric'. Output columns will be named {output_field}_p10 through {output_field}_p90.
        units (None | str | Unset): Units for the numeric forecast (e.g. 'USD per barrel', 'thousands'). Required when
            forecast_type is 'numeric'.
        categories_field (None | str | Unset): Name of the input column holding each row's candidate outcomes as a JSON
            array of strings (e.g. ["Labour", "Conservative", "Other"]). Required when forecast_type is 'categorical'. 2-50
            unique options per row. Options must be mutually exclusive and exhaustive (probabilities sum to exactly 100) —
            include an explicit 'Other' option when the list doesn't cover every outcome. The output 'probabilities' column
            holds a JSON object mapping each option to its probability (0-100).
        thresholds_field (None | str | Unset): Name of the input column holding each row's threshold conditions as a
            JSON array of numbers or strings, ordered from least strict to most strict (e.g. [80, 90, 100] or ["above $80",
            "above $90"] or ["before 2027-06", "before 2026-12"]). Required when forecast_type is 'thresholded'. 1-50 unique
            values per row (a single condition is accepted but is really a yes/no question — prefer forecast_type='binary'
            for a clean probability column). The output 'probabilities' column holds a JSON object mapping each condition to
            the probability (0-100) that it is satisfied.
        alternatives_field (None | str | Unset): Name of the input column holding each row's mutually exclusive decision
            alternatives as a JSON array of numbers or strings (e.g. ["$0 (no grant)", "$1-$100k", "more than $1m"]).
            Supplying it turns the forecast into a DECISION forecast: the outcome under each alternative is forecast as its
            own hypothetical, of whatever forecast_type you set: 'binary', 'numeric', or 'date'. output_field and units
            follow the same rules as a plain forecast of that type: the per-alternative outcome rides in one JSON-string
            column: 'probabilities' for a binary outcome or 'percentiles' for a numeric/date outcome, given that alternative
            is chosen. Mutually exclusive with condition / condition_field.
        intervention (None | str | Unset): Decision mode only (requires alternatives_field): the intervention
            assumptions — what executing an alternative means (publicity and signaling, timing, how the rest of the world
            responds in each branch). Omit to apply the default assumptions: the decision maker is deciding soon, all
            downstream consequences count (including other agents' reactions), the world responds realistically in every
            branch, and the forecast reasons through mechanism, never through what the decision would reveal about the
            world. Supplying this text replaces the default wholesale, so state the full assumptions (e.g. 'Assume the
            donation is anonymous and no other funder backfills.'). The same assumptions apply to every row of the task.
        condition (None | str | Unset): Makes the forecast CONDITIONAL: a single condition, the same for every input row
            and mapped over the list (e.g. a list of companies). The outcome (a forecast of forecast_type, taken from each
            row's question) is forecast both in the world where this condition holds and the world where it does not. State
            it in plain language; where it refers to the entity (e.g. 'the company'), the agent grounds it in each row.
            Mutually exclusive with condition_field. Conditional forecasts require effort_level 'HIGH'. The output adds per-
            branch columns suffixed '_given_condition' and '_given_not_condition'. For a decision, the user's or anyone
            else's, prefer alternatives_field (decision mode) instead.
        condition_field (None | str | Unset): Makes the forecast CONDITIONAL using a per-row condition: the name of the
            input column holding each row's own condition. Like 'condition' but varies per row. Mutually exclusive with
            condition.
        effort_level (ForecastEffortLevel | None | Unset): Effort level for the forecast. 'LOW' tends to be faster and
            cheaper. 'HIGH' tends to be more accurate. When not specified, defaults to 'HIGH'. 'categorical' and
            'thresholded' forecasts, as well as any conditional forecast, require 'HIGH'.
        batch_size (int | None | Unset): Rows researched together per forecasting agent. Decide by research overlap, not
            row count: when the rows are RELATED questions about one subject (one entity, market, or scenario across several
            horizons, variants, or metrics), set batch_size to the number of rows (up to 8) — the agents research the batch
            once and forecast each row, which costs roughly half of per-row research at the same effort level. When the rows
            are INDEPENDENT subjects, leave it unset: each row gets its own research pass (the default, and the right call
            when rows share little context). With effort_level 'high', batching requires a plain unconditional 'binary',
            'numeric', or 'date' forecast (categorical/thresholded, decision, and conditional forecasts always run per-row).
            With effort_level 'low', this is the rows-per-batch of the batched pipeline (default 4).
        world_model (None | Unset | WorldModel): What the forecast's world model (the consistency pass that reconciles
            it with related forecasts) may draw on. 'full': your account's earlier forecasts plus forecasts other users have
            published. 'account': only your account's earlier forecasts (your team's, on a team account). 'off': no
            consistency pass, so each row is exactly what its forecaster produced and nothing from this run informs later
            ones. Use 'off' when forecasts must be independent of each other, e.g. experiment arms or repeated runs of one
            question. Omit to use your account's default (set in account settings; 'full' unless changed).
        config (ForecastTaskConfig | None | Unset): Experimental per-task overrides of internal forecast pipeline
            parameters (forecaster/refiner ensembles, summarizer model, iteration budget). Internal accounts only. Every
            field is optional and defaults to the effort level's stock value; supplied list fields replace the default
            ensemble wholesale. Unknown keys and effort-mismatched fields are rejected at submit time.
    """

    input_: ForecastOperationInputType2 | list[ForecastOperationInputType1Item] | UUID
    task: str
    forecast_type: ForecastOperationForecastType
    session_id: None | Unset | UUID = UNSET
    webhook_url: None | str | Unset = UNSET
    output_field: None | str | Unset = UNSET
    units: None | str | Unset = UNSET
    categories_field: None | str | Unset = UNSET
    thresholds_field: None | str | Unset = UNSET
    alternatives_field: None | str | Unset = UNSET
    intervention: None | str | Unset = UNSET
    condition: None | str | Unset = UNSET
    condition_field: None | str | Unset = UNSET
    effort_level: ForecastEffortLevel | None | Unset = UNSET
    batch_size: int | None | Unset = UNSET
    world_model: None | Unset | WorldModel = UNSET
    config: ForecastTaskConfig | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.forecast_task_config import ForecastTaskConfig

        input_: dict[str, Any] | list[dict[str, Any]] | str
        if isinstance(self.input_, UUID):
            input_ = str(self.input_)
        elif isinstance(self.input_, list):
            input_ = []
            for input_type_1_item_data in self.input_:
                input_type_1_item = input_type_1_item_data.to_dict()
                input_.append(input_type_1_item)

        else:
            input_ = self.input_.to_dict()

        task = self.task

        forecast_type = self.forecast_type.value

        session_id: None | str | Unset
        if isinstance(self.session_id, Unset):
            session_id = UNSET
        elif isinstance(self.session_id, UUID):
            session_id = str(self.session_id)
        else:
            session_id = self.session_id

        webhook_url: None | str | Unset
        if isinstance(self.webhook_url, Unset):
            webhook_url = UNSET
        else:
            webhook_url = self.webhook_url

        output_field: None | str | Unset
        if isinstance(self.output_field, Unset):
            output_field = UNSET
        else:
            output_field = self.output_field

        units: None | str | Unset
        if isinstance(self.units, Unset):
            units = UNSET
        else:
            units = self.units

        categories_field: None | str | Unset
        if isinstance(self.categories_field, Unset):
            categories_field = UNSET
        else:
            categories_field = self.categories_field

        thresholds_field: None | str | Unset
        if isinstance(self.thresholds_field, Unset):
            thresholds_field = UNSET
        else:
            thresholds_field = self.thresholds_field

        alternatives_field: None | str | Unset
        if isinstance(self.alternatives_field, Unset):
            alternatives_field = UNSET
        else:
            alternatives_field = self.alternatives_field

        intervention: None | str | Unset
        if isinstance(self.intervention, Unset):
            intervention = UNSET
        else:
            intervention = self.intervention

        condition: None | str | Unset
        if isinstance(self.condition, Unset):
            condition = UNSET
        else:
            condition = self.condition

        condition_field: None | str | Unset
        if isinstance(self.condition_field, Unset):
            condition_field = UNSET
        else:
            condition_field = self.condition_field

        effort_level: None | str | Unset
        if isinstance(self.effort_level, Unset):
            effort_level = UNSET
        elif isinstance(self.effort_level, ForecastEffortLevel):
            effort_level = self.effort_level.value
        else:
            effort_level = self.effort_level

        batch_size: int | None | Unset
        if isinstance(self.batch_size, Unset):
            batch_size = UNSET
        else:
            batch_size = self.batch_size

        world_model: None | str | Unset
        if isinstance(self.world_model, Unset):
            world_model = UNSET
        elif isinstance(self.world_model, WorldModel):
            world_model = self.world_model.value
        else:
            world_model = self.world_model

        config: dict[str, Any] | None | Unset
        if isinstance(self.config, Unset):
            config = UNSET
        elif isinstance(self.config, ForecastTaskConfig):
            config = self.config.to_dict()
        else:
            config = self.config

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "input": input_,
                "task": task,
                "forecast_type": forecast_type,
            }
        )
        if session_id is not UNSET:
            field_dict["session_id"] = session_id
        if webhook_url is not UNSET:
            field_dict["webhook_url"] = webhook_url
        if output_field is not UNSET:
            field_dict["output_field"] = output_field
        if units is not UNSET:
            field_dict["units"] = units
        if categories_field is not UNSET:
            field_dict["categories_field"] = categories_field
        if thresholds_field is not UNSET:
            field_dict["thresholds_field"] = thresholds_field
        if alternatives_field is not UNSET:
            field_dict["alternatives_field"] = alternatives_field
        if intervention is not UNSET:
            field_dict["intervention"] = intervention
        if condition is not UNSET:
            field_dict["condition"] = condition
        if condition_field is not UNSET:
            field_dict["condition_field"] = condition_field
        if effort_level is not UNSET:
            field_dict["effort_level"] = effort_level
        if batch_size is not UNSET:
            field_dict["batch_size"] = batch_size
        if world_model is not UNSET:
            field_dict["world_model"] = world_model
        if config is not UNSET:
            field_dict["config"] = config

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.forecast_operation_input_type_1_item import ForecastOperationInputType1Item
        from ..models.forecast_operation_input_type_2 import ForecastOperationInputType2
        from ..models.forecast_task_config import ForecastTaskConfig

        d = dict(src_dict)

        def _parse_input_(data: object) -> ForecastOperationInputType2 | list[ForecastOperationInputType1Item] | UUID:
            try:
                if not isinstance(data, str):
                    raise TypeError()
                input_type_0 = UUID(data)

                return input_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            try:
                if not isinstance(data, list):
                    raise TypeError()
                input_type_1 = []
                _input_type_1 = data
                for input_type_1_item_data in _input_type_1:
                    input_type_1_item = ForecastOperationInputType1Item.from_dict(input_type_1_item_data)

                    input_type_1.append(input_type_1_item)

                return input_type_1
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            if not isinstance(data, dict):
                raise TypeError()
            input_type_2 = ForecastOperationInputType2.from_dict(data)

            return input_type_2

        input_ = _parse_input_(d.pop("input"))

        task = d.pop("task")

        forecast_type = ForecastOperationForecastType(d.pop("forecast_type"))

        def _parse_session_id(data: object) -> None | Unset | UUID:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                session_id_type_0 = UUID(data)

                return session_id_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | UUID, data)

        session_id = _parse_session_id(d.pop("session_id", UNSET))

        def _parse_webhook_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        webhook_url = _parse_webhook_url(d.pop("webhook_url", UNSET))

        def _parse_output_field(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        output_field = _parse_output_field(d.pop("output_field", UNSET))

        def _parse_units(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        units = _parse_units(d.pop("units", UNSET))

        def _parse_categories_field(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        categories_field = _parse_categories_field(d.pop("categories_field", UNSET))

        def _parse_thresholds_field(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        thresholds_field = _parse_thresholds_field(d.pop("thresholds_field", UNSET))

        def _parse_alternatives_field(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        alternatives_field = _parse_alternatives_field(d.pop("alternatives_field", UNSET))

        def _parse_intervention(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        intervention = _parse_intervention(d.pop("intervention", UNSET))

        def _parse_condition(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        condition = _parse_condition(d.pop("condition", UNSET))

        def _parse_condition_field(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        condition_field = _parse_condition_field(d.pop("condition_field", UNSET))

        def _parse_effort_level(data: object) -> ForecastEffortLevel | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                effort_level_type_0 = ForecastEffortLevel(data)

                return effort_level_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ForecastEffortLevel | None | Unset, data)

        effort_level = _parse_effort_level(d.pop("effort_level", UNSET))

        def _parse_batch_size(data: object) -> int | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(int | None | Unset, data)

        batch_size = _parse_batch_size(d.pop("batch_size", UNSET))

        def _parse_world_model(data: object) -> None | Unset | WorldModel:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                world_model_type_0 = WorldModel(data)

                return world_model_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | Unset | WorldModel, data)

        world_model = _parse_world_model(d.pop("world_model", UNSET))

        def _parse_config(data: object) -> ForecastTaskConfig | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                config_type_0 = ForecastTaskConfig.from_dict(data)

                return config_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(ForecastTaskConfig | None | Unset, data)

        config = _parse_config(d.pop("config", UNSET))

        forecast_operation = cls(
            input_=input_,
            task=task,
            forecast_type=forecast_type,
            session_id=session_id,
            webhook_url=webhook_url,
            output_field=output_field,
            units=units,
            categories_field=categories_field,
            thresholds_field=thresholds_field,
            alternatives_field=alternatives_field,
            intervention=intervention,
            condition=condition,
            condition_field=condition_field,
            effort_level=effort_level,
            batch_size=batch_size,
            world_model=world_model,
            config=config,
        )

        forecast_operation.additional_properties = d
        return forecast_operation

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
