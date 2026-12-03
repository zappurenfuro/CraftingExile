if __name__ == "__main__":
    import sys
    if "--self-test" in sys.argv:
        from craftingexile.selftest import main
        raise SystemExit(main())
    else:
        from craftingexile.app import main
        main()
