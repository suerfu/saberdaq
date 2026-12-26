#ifndef COSMOZLINK_H
    #define COSMOZLINK_H 1

#include <sys/types.h>

#include <memory>
#include <string>
#include <vector>


/// Byte stream to a Cosmo-Z: a TCP connection, a child process (ssh, or a program on this
/// computer) or a serial port. All failures and timeouts throw std::runtime_error.
class CosmoZLink {

public:

    static std::unique_ptr<CosmoZLink> OpenTCP( const std::string& host, int port, int timeout_ms );

    static std::unique_ptr<CosmoZLink> OpenProcess( const std::vector<std::string>& argv );

    static std::unique_ptr<CosmoZLink> OpenSerial( const std::string& device, int baud );

    ~CosmoZLink();

    void Write( const std::string& s );

    void Read( void* p, size_t n, int timeout_ms );
        //!< Reads exactly n bytes. The timeout restarts whenever data arrive.

    std::string ReadLine( int timeout_ms );
        //!< Reads up to a newline; returns the line without line ending.

private:

    CosmoZLink( int f, bool s, pid_t c ) : fd( f ), is_socket( s ), child( c ), pos( 0 ){}

    CosmoZLink( const CosmoZLink& ) = delete;
    CosmoZLink& operator=( const CosmoZLink& ) = delete;

    void Fill( int timeout_ms );

    int fd;
    bool is_socket;
    pid_t child;            // -1: none
    std::string buffer;     // received and not yet consumed: [pos, end)
    size_t pos;
};

#endif
