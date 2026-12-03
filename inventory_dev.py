"""Separate development entry point. Never starts the crafting application."""
if __name__ == "__main__":
    import sys
    if "--self-test" in sys.argv:
        from craftingexile.inventory_validation import main
    else:
        from craftingexile.inventory_app import main
    raise SystemExit(main())
