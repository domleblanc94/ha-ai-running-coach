"""One bounded version spelling for app metadata and immutable image tags."""
import argparse
import re

_PATTERN=re.compile(r'(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})\.(?:0|[1-9][0-9]{0,3})(?:rc[1-9][0-9]{0,3}|-[A-Za-z0-9][A-Za-z0-9.]{0,31})?\Z')


def validate_version(value):
    if not isinstance(value,str) or _PATTERN.fullmatch(value) is None:
        raise ValueError('Use a bounded major.minor.patch or major.minor.patchrcN release version.')
    return value


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('version')
    args=parser.parse_args(argv)
    try:
        validate_version(args.version)
    except ValueError as error:
        parser.error(str(error))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
