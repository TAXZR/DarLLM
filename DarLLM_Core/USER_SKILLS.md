# User skill artifact

Place a UTF-8 JSON manifest directly in the profile's data/skills directory. Include the usual id, name, description, category, module and function fields. Use a module name of the form app.skills.user.example and a source string containing one Python module, for example `def run(context, arguments): return arguments["value"]`. Source is limited to 128 KiB and the entire manifest to 256 KiB. Supply dependencies through the reviewed sandbox image; adjacent Python files are not imported from the host.

User skills require confirmation. The sandbox passes only the skill id, category and validated arguments, plus the source in the bounded read-only request. The worker compiles it inside the container. A packaged builtin with the same id takes precedence. Rebuild the sandbox image with the updated worker before testing this contract. Docker and a compatible prebuilt image are required.
Discovery accepts at most 128 directory entries. On Windows it requires a local fixed drive and pins direct directories during discovery. A linked, busy, or oversized directory is skipped.
