# TikTok safe-zone typography

Render a single editorial text block in the central-left portion of the 1080×1920 canvas.

- Use the project safe rectangle from x=96 to x=816 and y=560 to y=1280, measured from the top-left corner. Center the block inside that rectangle with its optical center near x=456, y=920. Reserve the right edge for action buttons and the bottom for captions.
- Leave 40 px of interior padding for the stroke, shadow, and up to 5% zoom in the MP4 preview. Measure the actual glyph bounds with Pillow before placing the block.
- Prefer a Vietnamese-capable editorial sans serif, starting at 80 px and stepping down to 36 px as needed. Wrap at word boundaries, keep at most three lines, and keep the text block at or below 284 px high.
- Use warm white text, a thin dark outline, and a soft shadow offset by 5 px. Preserve the central-left negative space in the background prompt so the overlay has room to breathe.
- Report the slot if the text cannot fit at the minimum type size. Keep the full line readable in the resulting PNG and preview.

These coordinates are a conservative project layout for left-to-right text. Actual UI coverage varies with caption length, placement, and interactive elements. [TikTok safe-zone guidance](https://ads.tiktok.com/resources/help/article/tiktok-auction-in-feed-ads)
