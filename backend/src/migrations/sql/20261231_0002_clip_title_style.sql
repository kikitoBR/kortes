-- How the title looks on this clip (style, place, colour, size, duration), picked in "Editar título".
-- NULL follows the video's own style.
ALTER TABLE generated_clips ADD COLUMN IF NOT EXISTS title_style JSONB;
