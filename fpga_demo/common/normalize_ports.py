from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
core = path.read_text()
head, rest = core.split('endmodule', 1)
aliases = {
    'invalidate_instructions_call': 'instruction_invalidate',
    'commit_status_retired': 'retired',
    'memory_control_turnover': 'core_turnover',
    'load_status_outstanding': 'live_loads',
}
for name, replacement in aliases.items():
    head = re.sub(r'(?<![.$\w])' + name + r'(?![$\w])', replacement, head)
ports = head.split('\n);', 1)[0]
stubs = []
assigns = []
for direction, name in (
    ('output', 'instruction_invalidate'), ('output', 'retired'),
    ('input', 'data_fence_done'), ('output', 'data_fence_request'),
    ('input', 'core_turnover'),
):
    if re.search(r'\b'+name+r'\b', ports):
        continue
    stubs.append('  '+direction+' logic '+name)
    if direction == 'output':
        assigns.append("  assign " + name + " = 1'b0;")
if stubs:
    start, body = head.split('\n);', 1)
    head = start + ',\n' + ',\n'.join(stubs) + '\n);\n' + '\n'.join(assigns) + body
core = head + 'endmodule' + rest
if re.search(r'assign load_count\$000 = load_count\[\s*0\s*\];', core):
    core, count = re.subn(
        r"(?m)^(\s*assign )load_count\$000(\s*=\s*3'd0;)$",
        r"\g<1>load_count[0]\2", core)
    assert count == 1
path.write_text(core)
