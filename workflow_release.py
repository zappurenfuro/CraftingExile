if __name__ == '__main__':
    import sys
    if len(sys.argv)==3 and sys.argv[1]=='--self-test':
        from craftingexile.workflow_selftest import run
        raise SystemExit(run(sys.argv[2]))
    from craftingexile.workflow_app import main
    raise SystemExit(main())
