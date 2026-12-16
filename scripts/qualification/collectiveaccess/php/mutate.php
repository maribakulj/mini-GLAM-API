<?php
/*
 * The harness's own changes to the CollectiveAccess instance (lots L5-h,
 * L5-i), through Providence's model: never by Silene, which only reads.
 *
 *   CA_DIR=... SILENE_ACTION=ACTION php mutate.php < idnos
 *
 * ACTION:
 *   modify  the preferred label gains " (révisé)"
 *   hide    access 0 (internal_only): no longer public
 *   show    access 1 (public_access) again
 *   delete  deleted (CollectiveAccess keeps a deleted row)
 *   purge   removed for good (the write probe, never a dataset object)
 *
 * The idnos (dataset ids) come on stdin, one per line. An idno that is not
 * an object stops the run before anything changes (exit 1).
 */

require_once(getenv('CA_DIR') . '/setup.php');

$action = getenv('SILENE_ACTION');
if (!in_array($action, ['modify', 'hide', 'show', 'delete', 'purge'], true)) {
	fwrite(STDERR, "mutate: unknown action $action\n");
	exit(2);
}
$locale = ca_locales::getDefaultCataloguingLocaleID();
$idnos = array_values(array_filter(array_map('trim', explode("\n", stream_get_contents(STDIN))), 'strlen'));
$objects = [];
foreach ($idnos as $idno) {
	$found = ca_objects::find(['idno' => $idno], ['returnAs' => 'modelInstances', 'includeDeleted' => $action === 'purge']);
	// The probe may have been created more than once (a harness run again).
	if (!is_array($found) || ($action === 'purge' ? count($found) < 1 : count($found) !== 1)) {
		fwrite(STDERR, "mutate: $idno is not one object\n");
		exit(1);
	}
	foreach ($found as $obj) { $objects[] = [$idno, $obj]; }
}
foreach ($objects as [$idno, $obj]) {
	switch ($action) {
		case 'modify':
			$label = $obj->get('ca_objects.preferred_labels.name');
			$obj->replaceLabel(['name' => $label . ' (révisé)'], $locale, $obj->getPreferredLabelID($locale), true);
			$done = $obj->update();
			break;
		case 'hide':
		case 'show':
			$obj->set('access', $action === 'hide' ? 0 : 1);
			$done = $obj->update();
			break;
		case 'delete':
			$done = $obj->delete(true);
			break;
		case 'purge':
			$done = $obj->delete(true, ['hard' => true]);
			break;
	}
	if (!$done) {
		fwrite(STDERR, "mutate: $action $idno: " . join('; ', $obj->getErrors()) . "\n");
		exit(1);
	}
	print "$action $idno\n";
}
