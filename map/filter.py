def make_filter_config(source, col, source_config, filter_configs, name=None, filter_type=None):
    """
    In-place edit the provided layer_configs for this source to add a new layer of layer_type
    """

    if filter_type is None: 
        if 'default_filter_type' in source_config['cols'][col]:
            filter_type = source_config['cols'][col]['default_filter_type']
        else: 
            raise ValueError(f"No filter type provided, and no default_filter_type inferred for {source}")

    if name is None or name == "":
        name = f"{source}_{filter_type}_filter"

    # if the name already exists, add _N suffix
    i = 1
    name_unadjusted = name
    while name in filter_configs:
        name = f"{name_unadjusted}_{i}"
        i += 1

    new_filter_config = {'type' : filter_type, 'col' : col}

    if filter_type == 'range':
        new_filter_config['range_lower'] = source_config['cols'][new_filter_config['col']]['min']
        new_filter_config['range_upper'] = source_config['cols'][new_filter_config['col']]['max']
        new_filter_config['range_filter_property'] = make_range_filter_property(source_config, new_filter_config) 
    
    return name, new_filter_config


def make_range_filter_property(source_config, filter_config):

    range_lower = source_config['cols'][filter_config['col']]['min']
    range_upper = source_config['cols'][filter_config['col']]['max']
    if ('range_lower' in filter_config) and ('range_upper' in filter_config):
        if (filter_config['range_lower'] is not None) and (filter_config['range_upper'] is not None):
            range_lower = filter_config['range_lower']
            range_upper = filter_config['range_upper']

    return ["all", [">=", ["get", filter_config['col']], range_lower], ["<=", ["get", filter_config['col']], range_upper]]
