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
# Rich wraps long log lines at ~80 columns (and truncates some, e.g. the
# "finished channels" summary), so a channel name may appear split across
# lines or only as a prefix. Match full names with flexible whitespace
# between words and word boundaries (case-insensitively: a truncated
# fragment may show a differently-cased alias of the name). For longer
# names also match a prefix with NO trailing boundary, since truncation
# cuts mid-name; the prefix is cut on a UTF-8 character boundary.
my %patterns;
my %prefix_patterns;
for my $name (@names) {
    next if length($name) < 3;
    my $pat = quotemeta($name);
    $pat =~ s/\\ /\\s+/g;
    $patterns{$pat} = 1;
    if (length($name) >= 16) {
        for my $plen (16, 12, 8) {
            my $prefix = substr($name, 0, $plen);
            $prefix =~ s/[\x80-\xFF]+$//;
            $prefix =~ s/\s+$//;
            if (length($prefix) >= 8) {
                my $ppat = quotemeta($prefix);
                $ppat =~ s/\\ /\\s+/g;
                $prefix_patterns{$ppat} = 1;
            }
        }
    }
}
my $name_re = @names ? join('|', map { "(?:$_)" } sort { length($b) <=> length($a) } keys %patterns) : undef;
my $prefix_re = %prefix_patterns ? join('|', map { "(?:$_)" } sort { length($b) <=> length($a) } keys %prefix_patterns) : undef;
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
    $log =~ s/(?<!\w)($name_re)(?!\w)/[redacted]/gi;
}
if ($prefix_re) {
    $log =~ s/(?<!\w)($prefix_re)/[redacted]/gi;
}

print $log;
