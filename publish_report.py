"""Prepare analyst sign-off or render an approved local initiation report."""
import argparse
from pathlib import Path
import sys

from integrated_desk.publication import prepare, publish


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'render'))
    parser.add_argument('run_folder', type=Path)
    args = parser.parse_args(argv)
    root = args.run_folder.expanduser().resolve()
    try:
        if args.action == 'prepare':
            path, reasons = prepare(root)
            print(f'Analyst sign-off template: {path}')
            if reasons:
                print('Publication is blocked for this snapshot.')
                for reason in reasons:
                    print(f'- {reason}')
        else:
            print(f'Published research report: {publish(root)}')
    except FileExistsError as error:
        print(f'Existing file kept: {error.filename}', file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
