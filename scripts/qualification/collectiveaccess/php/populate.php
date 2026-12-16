<?php
/*
 * Loads the CollectiveAccess projection of silene-synthetic-v1 (lot L5-h)
 * into a freshly installed Providence 2.0.12, through its own model, and
 * creates the dedicated account Silene reads with.
 *
 * Run by ca.sh install, never by Silene:
 *   CA_DIR=... SILENE_PROJECTION=projection.json SILENE_IDS_OUT=ca-ids.json \
 *   SILENE_READER_USER=... SILENE_READER_PASSWORD=... php populate.php
 *
 * The dedicated account's role (silene_reader) holds the actions a reader
 * needs and nothing else: GraphQL services, and searching objects,
 * collections and representations. Whether CollectiveAccess refuses it its
 * write points is measured afterwards over HTTP (write_points.py).
 *
 * Writes SILENE_IDS_OUT: the dataset ids to CollectiveAccess's primary
 * keys, and the dates CollectiveAccess refused (kept out, reported).
 * Any other error stops the load (exit 1).
 */

require_once(getenv('CA_DIR') . '/setup.php');

function fail(string $what, $model = null): void {
	$errors = $model ? join('; ', $model->getErrors()) : '';
	fwrite(STDERR, "populate: $what" . ($errors ? ": $errors" : '') . "\n");
	exit(1);
}

$projection = json_decode(file_get_contents(getenv('SILENE_PROJECTION')), true);
if (!is_array($projection)) { fail('cannot read the projection'); }
$locale = ca_locales::getDefaultCataloguingLocaleID();
$types = $projection['types'];
$ids = ['objects' => [], 'collections' => [], 'representations' => [], 'dates_refused' => []];

// Collections.
foreach ($projection['collections'] as $c) {
	$col = new ca_collections();
	$col->set(['type_id' => $types['collection'], 'idno' => $c['idno'], 'access' => $c['access'], 'status' => 0]);
	if (!$col->insert()) { fail("collection {$c['idno']}", $col); }
	if (!$col->addLabel(['name' => $c['label']], $locale, null, true)) { fail("collection label {$c['idno']}", $col); }
	if ($c['description']) {
		$col->addAttribute(['description' => $c['description'], 'locale_id' => $locale], 'description');
		if (!$col->update()) { fail("collection description {$c['idno']}", $col); }
	}
	$ids['collections'][$c['idno']] = (int)$col->getPrimaryKey();
}

// Objects, their values and collections.
foreach ($projection['objects'] as $o) {
	$obj = new ca_objects();
	$obj->set(['type_id' => $types['object'], 'idno' => $o['idno'], 'access' => $o['access'], 'status' => 0, 'locale_id' => $locale]);
	if (!$obj->insert()) { fail("object {$o['idno']}", $obj); }
	if (!$obj->addLabel(['name' => $o['label']], $locale, null, true)) { fail("object label {$o['idno']}", $obj); }
	if ($o['description']) {
		$obj->addAttribute(['description' => $o['description'], 'locale_id' => $locale], 'description');
	}
	foreach ($o['internal_notes'] as $note) {
		$obj->addAttribute(['internal_notes' => $note, 'locale_id' => $locale], 'internal_notes');
	}
	if ($o['provenance']) {
		$obj->addAttribute(['provenance' => $o['provenance'], 'locale_id' => $locale], 'provenance');
	}
	if ($o['notes']) {
		$obj->addAttribute(['notes' => $o['notes'], 'locale_id' => $locale], 'notes');
	}
	if (!$obj->update()) { fail("object values {$o['idno']}", $obj); }
	$id = (int)$obj->getPrimaryKey();
	// A date CollectiveAccess cannot parse is left out, and reported.
	if ($o['date']) {
		$obj->addAttribute(['dates_value' => $o['date'], 'dates_type' => null, 'locale_id' => $locale], 'date');
		if (!$obj->update()) {
			$ids['dates_refused'][$o['idno']] = $o['date'];
			$obj = new ca_objects($id);
		}
	}
	foreach ($o['collections'] as $cid) {
		if (!$obj->addRelationship('ca_collections', $ids['collections'][$cid], $types['collection_relation'])) {
			fail("object {$o['idno']} in $cid", $obj);
		}
	}
	$ids['objects'][$o['idno']] = $id;
}

// Relations between objects, then representations (no media file).
foreach ($projection['objects'] as $o) {
	$obj = new ca_objects($ids['objects'][$o['idno']]);
	foreach ($o['related'] as $rid) {
		if (!$obj->addRelationship('ca_objects', $ids['objects'][$rid], $types['object_relation'])) {
			fail("relation {$o['idno']} -> $rid", $obj);
		}
	}
	foreach ($o['representations'] as $r) {
		$rep = $obj->addRepresentation(null, $types['representation'], $locale, 0, $r['access'], $r['primary'], ['name' => $r['label']]);
		if (!$rep) { fail("representation {$r['key']}", $obj); }
		$ids['representations'][$r['key']] = (int)$rep;
	}
}

// The dedicated account and its role.
$role = new ca_user_roles();
$role->set(['name' => 'Silene reader', 'code' => 'silene_reader', 'description' => 'Reads objects, collections and representations through GraphQL']);
if (!$role->insert()) { fail('role', $role); }
$role->setRoleActions(['can_use_graphql_services', 'can_search_ca_objects', 'can_search_ca_collections', 'can_search_ca_object_representations']);
if (!$role->update()) { fail('role actions', $role); }
$user = new ca_users();
$user->set([
	'user_name' => getenv('SILENE_READER_USER'), 'password' => getenv('SILENE_READER_PASSWORD'),
	'email' => 'reader@qualification.silene.invalid', 'fname' => 'Silene', 'lname' => 'Reader',
	'active' => 1, 'userclass' => 0,
]);
if (!$user->insert()) { fail('user', $user); }
$user->addRoles(['silene_reader']);
$ids['reader'] = [
	'user_id' => (int)$user->getPrimaryKey(),
	'roles' => array_values(array_map(fn($r) => $r['code'], $user->getUserRoles())),
	'actions' => $role->getRoleActions(),
];

file_put_contents(getenv('SILENE_IDS_OUT'), json_encode($ids, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE) . "\n");
printf("populate: %d objects, %d collections, %d representations, %d dates refused\n",
	count($ids['objects']), count($ids['collections']), count($ids['representations']), count($ids['dates_refused']));
