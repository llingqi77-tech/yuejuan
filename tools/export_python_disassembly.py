"""Export bytecode evidence without importing or executing target modules."""
import argparse
import dis
import importlib.util
import io
import json
import marshal
from pathlib import Path
import types


def export(source, destination):
    raw = source.read_bytes()
    if raw[:4] != importlib.util.MAGIC_NUMBER:
        raise ValueError('Use the Python interpreter matching the input magic')
    root = marshal.loads(raw[16:])
    if not isinstance(root, types.CodeType):
        raise ValueError('Input does not contain a module code object')
    rows = []
    output = io.StringIO()

    def visit(code, parent):
        name = parent + '/' + code.co_name
        rows.append({'path': name, 'first_line': code.co_firstlineno,
                     'arguments': code.co_varnames[:code.co_argcount],
                     'names': code.co_names})
        output.write('\n### ' + name + '\n')
        dis.dis(code, file=output, depth=0)
        for value in code.co_consts:
            if isinstance(value, types.CodeType):
                visit(value, name)

    visit(root, source.stem)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / (source.stem + '.dis.txt')).write_text(output.getvalue(), encoding='utf-8')
    (destination / (source.stem + '.index.json')).write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print(source.name + ': ' + str(len(rows)) + ' code objects exported; no target execution')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    export(args.input, args.output)
