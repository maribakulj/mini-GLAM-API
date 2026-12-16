#!/usr/bin/perl
# Delete the harness's records listed in FILE, one dataset id per line,
# found by their 035$a (lot L5-b). Run inside the Koha container with
# koha-shell; the records go to deletedbiblio (OAI-PMH:DeletedRecord is
# persistent). Dies unless each id names exactly one record.
use Modern::Perl;
use C4::Context;
use C4::Biblio qw( DelBiblio );

my $file = shift or die "usage: delete_biblios.pl FILE\n";
open my $fh, '<:encoding(UTF-8)', $file or die "$file: $!\n";
my $dbh = C4::Context->dbh;
my $sth = $dbh->prepare(
    q{SELECT biblionumber FROM biblio_metadata
      WHERE ExtractValue(metadata, '//datafield[@tag="035"]/subfield[@code="a"]') = ?}
);
while ( my $id = <$fh> ) {
    chomp $id;
    next unless length $id;
    $sth->execute($id);
    my @found = map { $_->[0] } @{ $sth->fetchall_arrayref };
    die "expected one record for $id, found " . scalar(@found) . "\n" unless @found == 1;
    my $error = DelBiblio( $found[0] );
    die "DelBiblio $id ($found[0]): $error\n" if $error;
    say "deleted $id (biblionumber $found[0])";
}
close $fh;
