# Origin COM Automation 0.6.1

This visual update changes the icons, documentation and asset generation tools.
The only change under `src/` since 0.6.0 is the version string.

The [0.6.0 validation record](VALIDATION-0.6.0.md) documents the OriginPro 2024
checks and compatibility limits. No new live Origin runs are claimed for 0.6.1.

To verify the PNG sizes, transparency, palette and reproducible rendering,
install the test extras and run `python -m pytest tests/unit/test_brand_assets.py`.
