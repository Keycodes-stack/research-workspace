-- Public-web sources (manufacturer / standards / industry / commercial pages
-- fetched by retrieval/public_web.py) get their own origin so they are never
-- mistaken for scholarly-API papers.
ALTER TYPE source_origin ADD VALUE IF NOT EXISTS 'public_web';
