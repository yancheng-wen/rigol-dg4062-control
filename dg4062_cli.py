"""JSON command line interface for DG4062Control."""

from __future__ import annotations

import argparse
from contextlib import closing
from dataclasses import asdict
import json
import math
import sys

from rigol_usb import InstrumentError, WAVEFORMS, connect_generator, find_generators


SCHEMA_VERSION = 1
GENERATOR_FIELDS = ("waveform", "frequency", "amplitude", "amplitude_unit", "offset")


class UsageError(Exception):
    pass


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def numeric(text: str) -> float:
    try:
        value = float(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected a number") from error
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError("expected a finite number")
    return value


def parse_args(argv):
    parser = JsonArgumentParser(description="Control a RIGOL DG4062 and return JSON.")
    parser.add_argument("--resource", help="USB VISA resource when more than one DG4062 is present")
    generator_ops = parser.add_subparsers(dest="operation", required=True)
    generator_ops.add_parser("scan", help="List matching USB VISA resources")
    generator_ops.add_parser("status", help="Read both generator channels")
    gen_set = generator_ops.add_parser("set", help="Write one channel's parameters and read them back")
    gen_set.add_argument("--channel", type=int, choices=(1, 2), required=True)
    gen_set.add_argument("--waveform", type=str.upper, choices=tuple(WAVEFORMS))
    gen_set.add_argument("--frequency", type=numeric, metavar="HZ")
    gen_set.add_argument("--amplitude", type=numeric)
    gen_set.add_argument("--amplitude-unit", type=str.upper, choices=("VPP", "VRMS", "DBM"),
                         help="Assert the instrument's current amplitude unit without changing it")
    gen_set.add_argument("--offset", type=numeric, metavar="VOLTS")
    output = generator_ops.add_parser("output", help="Switch one generator output and verify its state")
    output.add_argument("channel", type=int, choices=(1, 2))
    output.add_argument("state", choices=("on", "off"))
    return parser.parse_args(argv)


def specified(args, fields):
    return {field: getattr(args, field) for field in fields if getattr(args, field) is not None}


def run(args):
    if args.operation == "scan":
        if args.resource:
            raise UsageError("generator scan lists all resources; omit --resource")
        return {"type": "generator"}, {"resources": find_generators()}, []
    changes = specified(args, GENERATOR_FIELDS) if args.operation == "set" else {}
    if args.operation == "set" and (not changes or changes.keys() == {"amplitude_unit"}):
        raise UsageError("generator set requires at least one waveform parameter")
    if "amplitude_unit" in changes and "amplitude" not in changes:
        raise UsageError("--amplitude-unit requires --amplitude")
    with closing(connect_generator(args.resource)) as generator:
        device = {"type": "generator", "model": generator.model,
                  "serial": generator.serial, "firmware": generator.firmware}
        errors = []
        if args.operation == "status":
            result = {index: asdict(state) for index, state in generator.states().items()}
        elif args.operation == "set":
            state, errors = generator.apply(args.channel, {key: str(value) for key, value in changes.items()})
            result = {"channel": args.channel, **asdict(state)}
        else:
            requested = args.state == "on"
            enabled = generator.set_output(args.channel, requested)
            result = {"channel": args.channel, "output": enabled}
            if requested != enabled:
                errors.append(f"CH{args.channel} 输出状态与请求不同")
        return device, result, errors


def main(argv=None) -> int:
    response = {"schema_version": SCHEMA_VERSION}
    try:
        args = parse_args(argv)
        device, result, errors = run(args)
        response.update(ok=not errors, device=device, result=result)
        if errors:
            response.update(error={"kind": "readback_mismatch", "messages": errors})
    except UsageError as error:
        response.update(ok=False, error={"kind": "usage", "message": str(error)})
    except (InstrumentError, OSError, ValueError) as error:
        response.update(ok=False, error={"kind": type(error).__name__, "message": str(error)})
    try:
        payload = json.dumps(response, ensure_ascii=True, allow_nan=False)
    except ValueError:
        response = {"schema_version": SCHEMA_VERSION, "ok": False,
                    "error": {"kind": "invalid_readback", "message": "仪器读回了非有限数值"}}
        payload = json.dumps(response, ensure_ascii=True)
    print(payload)
    if response["ok"]:
        return 0
    return 2 if response["error"]["kind"] == "usage" else 1


if __name__ == "__main__":
    sys.exit(main())
