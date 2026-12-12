# TikTok safe-zone typography

Render a single editorial text block in the lower center of the 1080×1920 canvas.

- Use the project safe rectangle from x=120 to x=900 and y=1200 to y=1500, measured from the top-left corner. Center the visible type near x=510 and y=1350. Reserve the right edge for action buttons and the bottom for captions.
- Leave 36 px of interior padding for the shadow and up to 5% zoom in the MP4 preview. Measure actual glyph bounds with Pillow before placing the block.
- Use Be Vietnam Pro Bold at 48–56 px, with Segoe UI Bold or Arial Bold as fallbacks. Wrap at word boundaries and keep the block to three lines or fewer.
- Use white text with a soft shadow offset downward by 4 px. Keep the lower-center area of the background quiet where a hook needs to sit.
- Report the slot if the text cannot fit at the minimum type size. Keep the full line readable in the resulting PNG and preview.

These coordinates are a conservative project layout for left-to-right text. Actual UI coverage varies with caption length, placement, and interactive elements. [TikTok safe-zone guidance](https://ads.tiktok.com/resources/help/article/tiktok-auction-in-feed-ads)
