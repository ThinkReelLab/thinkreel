# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import TypeVar
from pydantic import BaseModel

ConfigModel = TypeVar("ConfigModel", bound=BaseModel)


def _merge_configs(target_config: ConfigModel, source_config: ConfigModel) -> ConfigModel:
    """
    Intelligent merging of two configuration objects, updating only non empty properties

    Args:
        target_config: Target configuration object
        source_config: Source configuration object

    Returns:
        AgentConfig: Merged configuration object
    """
    # Create a copy of the target configuration
    merged_config = target_config.model_copy(deep=True)

    # Iterate over all fields in the source configuration
    for field_name in source_config.model_fields_set:
        update_value = getattr(source_config, field_name)

        # Skip None values
        if update_value is None:
            continue

        # Recursively merge nested models
        if hasattr(update_value, 'model_fields'):
            base_value = getattr(merged_config, field_name)

            # Recursively merge nested models
            if base_value is not None:
                merged_nested = _merge_configs(base_value, update_value)
                setattr(merged_config, field_name, merged_nested)
            else:
                setattr(merged_config, field_name, update_value)

        # Merge lists
        elif isinstance(update_value, list):
            # Merge lists
            if update_value:
                setattr(merged_config, field_name, update_value)

        # Merge dictionaries
        elif isinstance(update_value, dict):
            # Merge dictionaries
            if update_value:
                setattr(merged_config, field_name, update_value)

        # Merge other basic types
        else:
            setattr(merged_config, field_name, update_value)

    return merged_config
