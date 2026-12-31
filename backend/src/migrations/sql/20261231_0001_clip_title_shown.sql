-- Whether the person chose to show a title on this clip ("Editar título", "Ajustar com IA").
-- NULL follows the video's own setting ("Título no início").
ALTER TABLE generated_clips ADD COLUMN IF NOT EXISTS title_shown BOOLEAN;
