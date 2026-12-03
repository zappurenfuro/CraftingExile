"""Read-only viewer. Status is published from the Duo workflow's memory."""
import argparse
from pathlib import Path

if __name__=='__main__':
    from craftingexile.monitor_feed import default_feed
    parser=argparse.ArgumentParser()
    parser.add_argument('--feed',type=Path,default=default_feed())
    args=parser.parse_args()
    from craftingexile.monitor_app import main
    raise SystemExit(main(args.feed))
