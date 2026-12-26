#include "CosmoZLink.h"

#include <fcntl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstring>
#include <stdexcept>

using std::string;

namespace {

std::runtime_error Error( const string& what ){
    return std::runtime_error( what+": "+strerror( errno ) );
}

bool WaitFor( int fd, short events, int timeout_ms ){
    pollfd p = { fd, events, 0 };
    int r;
    do
        r = poll( &p, 1, timeout_ms );
    while( r<0 && errno==EINTR );
    return r>0;
}

}


std::unique_ptr<CosmoZLink> CosmoZLink::OpenTCP( const string& host, int port, int timeout_ms ){

    addrinfo hints;
    memset( &hints, 0, sizeof( hints ) );
    hints.ai_socktype = SOCK_STREAM;
    addrinfo* list = 0;
    int rc = getaddrinfo( host.c_str(), std::to_string( port ).c_str(), &hints, &list );
    if( rc!=0 )
        throw std::runtime_error( "cannot resolve "+host+": "+gai_strerror( rc ) );

    int fd = -1;
    int error = 0;
    for( addrinfo* a = list; a!=0 && fd<0; a = a->ai_next ){
        fd = socket( a->ai_family, a->ai_socktype | SOCK_CLOEXEC | SOCK_NONBLOCK, a->ai_protocol );
        if( fd<0 ){
            error = errno;
            continue;
        }
        error = connect( fd, a->ai_addr, a->ai_addrlen )==0 ? 0 : errno;
        if( error==EINPROGRESS ){
            error = ETIMEDOUT;
            if( WaitFor( fd, POLLOUT, timeout_ms ) ){
                socklen_t n = sizeof( error );
                getsockopt( fd, SOL_SOCKET, SO_ERROR, &error, &n );
            }
        }
        if( error!=0 ){
            close( fd );
            fd = -1;
        }
    }
    freeaddrinfo( list );
    if( fd<0 ){
        errno = error;
        throw Error( "cannot connect to "+host+":"+std::to_string( port ) );
    }
    int one = 1;
    setsockopt( fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof( one ) );
    return std::unique_ptr<CosmoZLink>( new CosmoZLink( fd, true, -1 ) );
}


std::unique_ptr<CosmoZLink> CosmoZLink::OpenProcess( const std::vector<string>& args ){

    std::vector<char*> argv;
    for( const string& a : args )
        argv.push_back( const_cast<char*>( a.c_str() ) );
    argv.push_back( 0 );

    int s[2];
    if( socketpair( AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, s )!=0 )
        throw Error( "socketpair" );
    pid_t pid = fork();
    if( pid==0 ){       // only async-signal-safe calls until exec
        setpgid( 0, 0 );    // Ctrl-C is for polaris, which then closes the link in order
        dup2( s[1], 0 );
        dup2( s[1], 1 );
        sigset_t none;
        sigemptyset( &none );
        sigprocmask( SIG_SETMASK, &none, 0 );
        signal( SIGINT, SIG_DFL );
        signal( SIGPIPE, SIG_DFL );
        execvp( argv[0], &argv[0] );
        _exit( 127 );
    }
    close( s[1] );
    if( pid<0 ){
        close( s[0] );
        throw Error( "fork" );
    }
    fcntl( s[0], F_SETFL, O_NONBLOCK );
    return std::unique_ptr<CosmoZLink>( new CosmoZLink( s[0], true, pid ) );
}


std::unique_ptr<CosmoZLink> CosmoZLink::OpenSerial( const string& device, int baud ){

    speed_t speed;
    switch( baud ){
        case 9600   : speed = B9600; break;
        case 57600  : speed = B57600; break;
        case 115200 : speed = B115200; break;
        case 230400 : speed = B230400; break;
        case 460800 : speed = B460800; break;
        case 921600 : speed = B921600; break;
        default : throw std::runtime_error( "unsupported baud rate "+std::to_string( baud ) );
    }
    int fd = open( device.c_str(), O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC );
    if( fd<0 )
        throw Error( "cannot open "+device );
    termios t;
    if( tcgetattr( fd, &t )!=0 ){
        close( fd );
        throw Error( device+" is not a serial port" );
    }
    cfmakeraw( &t );
    t.c_cflag |= CLOCAL | CREAD;
    cfsetspeed( &t, speed );
    tcsetattr( fd, TCSANOW, &t );
    tcflush( fd, TCIOFLUSH );
    return std::unique_ptr<CosmoZLink>( new CosmoZLink( fd, false, -1 ) );
}


CosmoZLink::~CosmoZLink(){
    close( fd );
    if( child>0 ){
        // The child sees the end of its input and exits; insist after one second.
        for( int i=0; i<100; i++ ){
            if( waitpid( child, 0, WNOHANG )!=0 )
                return;
            usleep( 10000 );
        }
        kill( child, SIGKILL );
        waitpid( child, 0, 0 );
    }
}


void CosmoZLink::Write( const string& s ){
    size_t sent = 0;
    while( sent<s.size() ){
        ssize_t n = is_socket ? send( fd, s.data()+sent, s.size()-sent, MSG_NOSIGNAL )
                              : write( fd, s.data()+sent, s.size()-sent );
        if( n>0 )
            sent += n;
        else if( n<0 && errno==EINTR )
            continue;
        else if( n<0 && ( errno==EAGAIN || errno==EWOULDBLOCK ) ){
            if( !WaitFor( fd, POLLOUT, 5000 ) )
                throw std::runtime_error( "timeout while sending to the Cosmo-Z" );
        }
        else
            throw Error( "connection to the Cosmo-Z lost" );
    }
}


void CosmoZLink::Fill( int timeout_ms ){
    if( !WaitFor( fd, POLLIN, timeout_ms ) )
        throw std::runtime_error( "timeout: no answer from the Cosmo-Z" );
    if( pos>0 ){
        buffer.erase( 0, pos );
        pos = 0;
    }
    char tmp[65536];
    ssize_t n = read( fd, tmp, sizeof( tmp ) );
    if( n>0 )
        buffer.append( tmp, n );
    else if( n==0 )
        throw std::runtime_error( "connection closed by the Cosmo-Z" );
    else if( errno!=EINTR && errno!=EAGAIN && errno!=EWOULDBLOCK )
        throw Error( "connection to the Cosmo-Z lost" );
}


void CosmoZLink::Read( void* p, size_t n, int timeout_ms ){
    char* out = static_cast<char*>( p );
    while( n>0 ){
        if( pos==buffer.size() )
            Fill( timeout_ms );
        size_t k = std::min( n, buffer.size()-pos );
        memcpy( out, buffer.data()+pos, k );
        pos += k;
        out += k;
        n -= k;
    }
}


string CosmoZLink::ReadLine( int timeout_ms ){
    size_t searched = 0;    // relative to pos, which Fill may move
    while( true ){
        size_t eol = buffer.find( '\n', pos+searched );
        if( eol!=string::npos ){
            string line = buffer.substr( pos, eol-pos );
            pos = eol+1;
            while( !line.empty() && line.back()=='\r' )
                line.pop_back();
            return line;
        }
        searched = buffer.size()-pos;
        Fill( timeout_ms );
    }
}
