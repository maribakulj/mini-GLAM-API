<?php
/*
 * Change the harness's descriptions at the source, for the generic
 * OAI-PMH suite (lot L5-c) and the AtoM suite (lot L5-g): their harvests
 * need real changes with real datestamps. Run inside the AtoM container by
 * `atom.sh mutate`, through AtoM's own task runner and model:
 *
 *   SILENE_ACTION=ACTION php symfony tools:run /silene/mutate.php < ids
 *
 * one dataset id per line (the description's legacy id, keymap):
 *   modify  append " (révisé)" to the title
 *   hide    publication status back to draft (the description only)
 *   show    publication status published
 *   delete  delete the description
 * Each change is saved like AtoM's own forms and tasks do (save(): the
 * datestamp moves, the search index follows). Fails unless every id names
 * one description of the import, before any change. Never run by Silene,
 * which only reads AtoM.
 */

$silene_action = (string) getenv('SILENE_ACTION');
if (!in_array($silene_action, ['modify', 'hide', 'show', 'delete'], true)) {
    fwrite(STDERR, "SILENE_ACTION must be modify, hide, show or delete\n");

    exit(2);
}

$silene_targets = [];
foreach (file('php://stdin', FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES) as $silene_line) {
    $silene_id = trim($silene_line);
    if ('' === $silene_id) {
        continue;
    }
    $silene_found = QubitPdo::fetchAll(
        'SELECT target_id FROM keymap WHERE source_name = ? AND target_name = ? AND source_id = ?',
        ['silene-synthetic-v1', 'information_object', $silene_id]
    );
    if (1 !== count($silene_found)) {
        fwrite(STDERR, sprintf("expected one description for %s, found %d\n", $silene_id, count($silene_found)));

        exit(1);
    }
    $silene_object = QubitInformationObject::getById($silene_found[0]->target_id);
    if (null === $silene_object) {
        fwrite(STDERR, "description {$silene_found[0]->target_id} of {$silene_id} is gone\n");

        exit(1);
    }
    $silene_targets[$silene_id] = $silene_object;
}
if (!$silene_targets) {
    fwrite(STDERR, "no description named on stdin\n");

    exit(1);
}

foreach ($silene_targets as $silene_id => $silene_object) {
    switch ($silene_action) {
        case 'modify':
            $silene_object->setTitle($silene_object->getTitle(['sourceCulture' => true]).' (révisé)', ['sourceCulture' => true]);
            $silene_object->save();

            break;

        case 'hide':
            $silene_object->setPublicationStatus(QubitTerm::PUBLICATION_STATUS_DRAFT_ID);
            $silene_object->save();

            break;

        case 'show':
            $silene_object->setPublicationStatus(QubitTerm::PUBLICATION_STATUS_PUBLISHED_ID);
            $silene_object->save();

            break;

        case 'delete':
            $silene_object->delete();

            break;
    }
    echo "{$silene_action} {$silene_id} (information object {$silene_object->id})\n";
}
