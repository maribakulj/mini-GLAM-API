-- Every record of the instance with its 035$a, live or deleted (lot L5-b).
-- install.sh keeps the dataset's records only (export_ids.py).
SELECT 'live', biblionumber,
       ExtractValue(metadata, '//datafield[@tag="035"]/subfield[@code="a"]')
FROM biblio_metadata
UNION ALL
SELECT 'deleted', biblionumber,
       ExtractValue(metadata, '//datafield[@tag="035"]/subfield[@code="a"]')
FROM deletedbiblio_metadata;
