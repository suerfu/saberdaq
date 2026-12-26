/// \file PrintUsage.h
/// Declares PrintUsage(), which prints the saberdaq-specific command-line options.
///
/// `polaris --help libsaberdaq.so` loads this library and calls PrintUsage() to append these
/// options to its own help text. The function has C linkage so that it can be looked up in the
/// shared library by its unmangled name.

#ifndef USAGE
#define USAGE 1

extern "C" {

    /// Prints the command-line options understood by the saberdaq modules to standard output.
    void PrintUsage();
}

#endif
