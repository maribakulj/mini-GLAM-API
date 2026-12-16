#!/usr/bin/perl
# Change the harness's records at the source, for the generic OAI-PMH
# suite (lot L5-c) and the Koha suite (lot L5-d): their incremental
# harvests need real changes with real datestamps. Run inside the Koha
# container with koha-shell, by `koha.sh mutate`; never by Silene, which
# only reads Koha.
#
# Usage: perl mutate.pl ACTION < ids   (one dataset id per line, its 035$a)
#   modify      append " (révisé)" to the title (245$a, UNIMARC 200$a)
#   hide        suppress the record from the OPAC (942$n = 1)
#   show        lift that suppression (942$n removed)
#   delete      delete the record and its items (to deletedbiblio, deleteditems)
#   hide-items  add the barcodes of the record's items to the OpacHiddenItems
#               rules: every item hidden, the record is hidden from the OPAC
#               (OpacHiddenItemsHidesRecord) without being changed, its
#               datestamp included (decision I-44)
#   show-items  remove those barcodes from the rules
# Dies unless each id names exactly one live record, before any change.
use Modern::Perl;
use utf8;
use C4::Context;
use C4::Biblio qw( DelBiblio ModBiblio );
use Koha::Biblios;
use MARC::Field;
use YAML::XS;

binmode STDIN,  ':encoding(UTF-8)';
binmode STDOUT, ':encoding(UTF-8)';

my $action = shift // '';
die "usage: mutate.pl modify|hide|show|delete|hide-items|show-items < ids\n"
    unless $action =~ /^(?:modify|hide|show|delete|hide-items|show-items)$/;

my $dbh = C4::Context->dbh;
my $sth = $dbh->prepare(
    q{SELECT biblionumber FROM biblio_metadata
      WHERE ExtractValue(metadata, '//datafield[@tag="035"]/subfield[@code="a"]') = ?}
);
my @targets;
while ( my $id = <STDIN> ) {
    chomp $id;
    next unless length $id;
    $sth->execute($id);
    my @found = map { $_->[0] } @{ $sth->fetchall_arrayref };
    die "expected one live record for $id, found " . scalar(@found) . "\n" unless @found == 1;
    push @targets, [ $id, $found[0] ];
}
die "no record named on stdin\n" unless @targets;

if ( $action eq 'hide-items' || $action eq 'show-items' ) {
    # The rules change; the records do not.
    my $rules = C4::Context->yaml_preference('OpacHiddenItems') // {};
    die "OpacHiddenItems is not a mapping\n" unless ref $rules eq 'HASH';
    my %barcodes = map { $_ => 1 } @{ $rules->{barcode} // [] };
    for my $target (@targets) {
        my ( $id, $number ) = @$target;
        my @items = Koha::Biblios->find($number)->items->as_list;
        die "$id has no item: OpacHiddenItems cannot hide it\n" unless @items;
        for my $item (@items) {
            my $barcode = $item->barcode // die "an item of $id has no barcode\n";
            if   ( $action eq 'hide-items' ) { $barcodes{$barcode} = 1 }
            else                             { delete $barcodes{$barcode} }
        }
        say "$action $id (biblionumber $number, " . scalar(@items) . " items)";
    }
    if (%barcodes) { $rules->{barcode} = [ sort keys %barcodes ] }
    else           { delete $rules->{barcode} }
    C4::Context->set_preference( 'OpacHiddenItems', YAML::XS::Dump($rules) );
    exit 0;
}

my $title_tag = C4::Context->preference('marcflavour') eq 'UNIMARC' ? '200' : '245';
for my $target (@targets) {
    my ( $id, $number ) = @$target;
    if ( $action eq 'delete' ) {
        # Koha refuses to delete a record that still has items.
        for my $item ( Koha::Biblios->find($number)->items->as_list ) {
            my $deleted = $item->safe_delete;
            die "item " . $item->itemnumber . " of $id: cannot be deleted\n" unless $deleted;
        }
        my $error = DelBiblio($number);
        die "DelBiblio $id ($number): $error\n" if $error;
        say "deleted $id (biblionumber $number)";
        next;
    }
    my $biblio = Koha::Biblios->find($number) or die "no biblio $number for $id\n";
    my $record = $biblio->metadata->record;
    if ( $action eq 'modify' ) {
        my $field = $record->field($title_tag) or die "$id has no $title_tag\n";
        $field->update( a => ( $field->subfield('a') // '' ) . ' (révisé)' );
    } else {
        my $field = $record->field('942');
        unless ($field) {
            $field = MARC::Field->new( '942', ' ', ' ', c => 'SLNDOC' );
            $record->insert_fields_ordered($field);
        }
        $field->delete_subfield( code => 'n' );
        $field->add_subfields( n => '1' ) if $action eq 'hide';
    }
    ModBiblio( $record, $number, $biblio->frameworkcode );
    say "$action $id (biblionumber $number)";
}
