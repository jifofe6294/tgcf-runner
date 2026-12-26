#!/usr/bin/perl
use strict;
use warnings;

my $names_file = shift @ARGV;
my %names;
if (defined $names_file && open my $fh, '<', $names_file) {
    while (my $name = <$fh>) {
        chomp $name;
        $names{$name} = 1 if length $name;
    }
    close $fh;
}

my @names = sort { length($b) <=> length($a) } keys %names;
my $name_re = @names ? join('|', map { quotemeta } grep { length($_) >= 3 } @names) : undef;
my $short_re = join('|', map { quotemeta } grep { length($_) < 3 } @names);

my $log = do { local $/; <> };

# tgcf logs account identities, sometimes wrapped across lines:
#   Alternate account 2 (Account Name       past.py:263
#                                   (@user)) connected
$log =~ s/((?:Primary|Alternate|Account)\b[^\n]*?\([^)\n]*?(?:\n[^)\n]*?)?\(@[^)\n]*\)[ \t]*\)+)/[redacted]/g;

# Any remaining parenthesized @username (possibly wrapped).
$log =~ s/\([\s\S]*?\(@[^)\n]*\)[ \t]*\)+[ \t]*/[redacted]/g;

# Redact configured source/destination channel names, longest first.
# Lookarounds avoid replacing short names such as "tg" inside "tgcf".
if ($short_re) {
    $log =~ s/(?<!\S)($short_re)(?!\S)/[redacted]/g;
}
if ($name_re) {
    $log =~ s/(?<!\w)($name_re)(?!\w)/[redacted]/g;
}

print $log;
