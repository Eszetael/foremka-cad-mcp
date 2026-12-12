# Tool names exposed by Foremka CAD 0.4.35

This project does **not** bundle Foremka's tool descriptions, schemas or instruction
text. Only the names below are kept as a compatibility list (facts, not vendor
prose). The full catalogue is fetched from the running program and cached at
runtime under the platform cache directory (`catalog-<version>.json`, mode 0600).

`status`, `reference`, `run_script`, `read_model`, `views`, `viewport`, `measure`,
`inspect_body`, `get_selection`, `set_parameter`, `delete_parameter`,
`save_project`, `open_project`, `undo_last_script`, `stop_script`, `workspace`,
`cam`, `electronics`, `simulation`, `drawing`, `furniture`, `building`, `history`,
`ui`.
