#include "SaberGraphics.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cerrno>
#include <cstring>
#include <sstream>


extern "C" SaberGraphics* create_SaberGraphics( plrsController* c ){ return new SaberGraphics(c);}

extern "C" void destroy_SaberGraphics( SaberGraphics* p ){ delete p;}


namespace {

// Escapes a string for use inside a JSON string literal.
std::string JsonString( const std::string& s ){
    std::ostringstream os;
    os << '"';
    for( unsigned char c : s ){
        switch( c ){
            case '"'  : os << "\\\""; break;
            case '\\' : os << "\\\\"; break;
            case '\n' : os << "\\n"; break;
            case '\t' : os << "\\t"; break;
            default :
                if( c<0x20 ){
                    char buf[8];
                    snprintf( buf, sizeof( buf ), "\\u%04x", c );
                    os << buf;
                }
                else
                    os << c;
        }
    }
    os << '"';
    return os.str();
}


void AppendU32( std::string& s, uint32_t v ){
    for( int i=0; i<4; i++ )
        s += static_cast<char>( (v>>(8*i)) & 0xff );
}

}



SaberGraphics::SaberGraphics( plrsController* c ) : plrsStateMachine( c ){
    next_addr = -1;
    listen_fd = -1;
    port = 6510;
    bind_addr = "127.0.0.1";
    update_interval = 0.2;
    paused = false;
    nb_published = 0;
}



SaberGraphics::~SaberGraphics(){
    CloseServer();
}



int SaberGraphics::GetNextModuleID(){
    if( next_addr<0 ){
        std::string path = "/module/"+GetModuleName()+"/";
        std::string next_module = cparser->GetString( path+"next_module", "" );
        if( next_module=="" )
            next_module = cparser->GetString( path+"next", "" );
        if( next_module!="" )
            next_addr = ctrl->GetIDByName( next_module );
        if( next_module=="" || next_addr<0 ){
            Print( "Next module not specified. Setting up loop-back.\n", INFO );
            next_addr = ctrl->GetIDByName( GetModuleName() );
        }
    }
    return next_addr;
}



void SaberGraphics::Configure(){

    std::string path = "/module/"+GetModuleName()+"/";

    port = cparser->GetInt( path+"port", port );
    bind_addr = cparser->GetString( path+"bind", bind_addr );
    if( cparser->Find( path+"update_interval" ) )
        update_interval = cparser->GetDouble( path+"update_interval", update_interval );
    else
        update_interval = cparser->GetDouble( path+"refresh_rate", update_interval );
    if( update_interval<0 )
        update_interval = 0;

    next_addr = -1;
    GetNextModuleID();

    // A streaming problem must not stop data taking: report it and only pass data through.
    if( !OpenServer() )
        Print( "Live event streaming is disabled.\n", ERR );

    // The DAQ module sends one template event (header) during configuration; pass it on.
    void* rdo = 0;
    while( rdo==0 && GetState()==CONFIG )
        rdo = PullFromBuffer();
    if( rdo!=0 )
        PushToBuffer( GetNextModuleID(), rdo );

    Print( "SaberGraphics configured\n", DETAIL );
}



void SaberGraphics::Deconfigure(){

    // Pass on everything still queued (e.g. the closing header), then stop streaming.
    for( int idle=0; idle<100; ){
        void* rdo = PullFromBuffer();
        if( rdo!=0 ){
            PushToBuffer( GetNextModuleID(), rdo );
            idle = 0;
        }
        else{
            ++idle;
            usleep( 1000 );
        }
    }

    CloseServer();
    std::ostringstream ss;
    ss << "SaberGraphics deconfigured, " << nb_published << " events streamed\n";
    Print( ss.str(), DETAIL );
}



void SaberGraphics::Run(){

    AcceptClients();

    void* rdo = PullFromBuffer();

    if( rdo!=0 ){
        SaberDAQData* data = reinterpret_cast<SaberDAQData*>( rdo );
        if( !data->IsHeader() )
            Publish( data );    // copies what it needs before the buffer is passed on
        PushToBuffer( GetNextModuleID(), rdo );
    }

    FlushClients();

    if( rdo==0 )
        usleep( 200 );
}



void SaberGraphics::CommandHandler(){

    plrsCommand cmd = PullCommand();

    if( cmd.cmd=="pause" ){
        paused = true;
        Print( "Live streaming paused\n", INFO );
    }
    else if( cmd.cmd=="go" ){
        paused = false;
        Print( "Live streaming resumed\n", INFO );
    }
}



bool SaberGraphics::OpenServer(){

    CloseServer();

    listen_fd = socket( AF_INET, SOCK_STREAM, 0 );
    if( listen_fd<0 ){
        Print( "Cannot create socket: "+std::string( strerror( errno ) )+"\n", ERR );
        return false;
    }

    int yes = 1;
    setsockopt( listen_fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof( yes ) );

    sockaddr_in addr;
    memset( &addr, 0, sizeof( addr ) );
    addr.sin_family = AF_INET;
    addr.sin_port = htons( port );
    if( inet_pton( AF_INET, bind_addr.c_str(), &addr.sin_addr )!=1 ){
        Print( "Invalid bind address "+bind_addr+" (use a numeric IPv4 address)\n", ERR );
        CloseServer();
        return false;
    }

    if( bind( listen_fd, reinterpret_cast<sockaddr*>( &addr ), sizeof( addr ) )<0
        || listen( listen_fd, 8 )<0 ){
        std::ostringstream ss;
        ss << "Cannot listen on " << bind_addr << ":" << port << ": " << strerror( errno ) << "\n";
        Print( ss.str(), ERR );
        CloseServer();
        return false;
    }

    fcntl( listen_fd, F_SETFL, fcntl( listen_fd, F_GETFL, 0 ) | O_NONBLOCK );

    std::ostringstream ss;
    ss << "Streaming events on " << bind_addr << ":" << port << " (python/saberdaq-monitor.py)\n";
    Print( ss.str(), INFO );
    return true;
}



void SaberGraphics::CloseServer(){
    for( Client& c : clients )
        close( c.fd );
    clients.clear();
    if( listen_fd>=0 )
        close( listen_fd );
    listen_fd = -1;
}



void SaberGraphics::AcceptClients(){
    if( listen_fd<0 )
        return;
    int fd;
    while( (fd = accept( listen_fd, 0, 0 ))>=0 ){
        fcntl( fd, F_SETFL, fcntl( fd, F_GETFL, 0 ) | O_NONBLOCK );
        Client c;
        c.fd = fd;
        c.sent = 0;
        clients.push_back( c );
        Print( "Live viewer connected\n", INFO );
    }
}



void SaberGraphics::FlushClients(){
    for( size_t i=0; i<clients.size(); ){
        Client& c = clients[i];
        bool broken = false;
        while( c.sent<c.out.size() ){
            ssize_t n = send( c.fd, c.out.data()+c.sent, c.out.size()-c.sent, MSG_NOSIGNAL );
            if( n>0 )
                c.sent += n;
            else{
                if( n<0 && ( errno==EAGAIN || errno==EWOULDBLOCK || errno==EINTR ) )
                    break;      // try again on the next call
                broken = true;
                break;
            }
        }
        if( c.sent>=c.out.size() ){
            c.out.clear();
            c.sent = 0;
        }
        if( broken ){
            close( c.fd );
            clients.erase( clients.begin()+i );
            Print( "Live viewer disconnected\n", INFO );
        }
        else
            ++i;
    }
}



void SaberGraphics::Publish( SaberDAQData* data ){

    if( paused || clients.empty() || data->size()==0 )
        return;

    std::chrono::steady_clock::time_point now = std::chrono::steady_clock::now();
    if( nb_published>0 && std::chrono::duration<double>( now-last_publish ).count()<update_interval )
        return;

    // Only clients that have received the previous event get a new one; slow clients skip events.
    bool any_idle = false;
    for( const Client& c : clients )
        any_idle = any_idle || c.out.empty();
    if( !any_idle )
        return;

    std::string msg = Encode( data );
    if( msg.empty() )
        return;

    for( Client& c : clients ){
        if( c.out.empty() ){
            c.out = msg;
            c.sent = 0;
        }
    }
    last_publish = now;
    ++nb_published;
}



std::string SaberGraphics::Encode( SaberDAQData* data ){

    std::vector<CAENV1720Parameter> adc = data->GetADCParameters();
    const std::vector<CosmoZParameter>& csz = data->GetCosmoZParameters();
        // the data hold either V1720 or Cosmo-Z boards

    std::ostringstream hdr;
    std::string payload;

    hdr << "{\"version\":1"
        << ",\"event_index\":" << data->GetEventIndex()
        << ",\"timestamp\":" << data->GetTimeStamp()
        << ",\"sampling_period_ns\":4.0"
        << ",\"boards\":[";

    for( unsigned int b=0; b<data->size(); b++ ){

        SaberBoardRawData& raw = (*data)[b];
        unsigned int nch = raw.GetNChannelEnabled();
        unsigned int mask = raw.GetChannelMask();
        unsigned int nsamp = nch>0 ? raw.samp_per_chan() : 0;

        if( b>0 )
            hdr << ",";
        hdr << "{\"index\":" << b
            << ",\"board_id\":" << raw.GetBoardID()
            << ",\"counter\":" << raw.GetEventID()
            << ",\"trigger_time_tag\":" << raw.GetTimeTag()
            << ",\"channel_mask\":" << mask
            << ",\"samples\":" << nsamp;

        if( b<adc.size() ){
            hdr << ",\"pre_trigger_samples\":" << adc[b].pre_trig_sample
                << ",\"trigger_over_threshold\":" << ( adc[b].trig_over_threshold ? "true" : "false" );
        }
        else if( b<csz.size() ){
            hdr << ",\"pre_trigger_samples\":" << csz[b].pre_trig_sample
                << ",\"trigger_over_threshold\":" << ( csz[b].trig_over_threshold ? "true" : "false" )
                << ",\"sampling_period_ns\":" << 1000./csz[b].sampling_mhz
                << ",\"adc_bits\":" << CosmoZParameter::ADC_BITS
                << ",\"time_tag_ns\":" << 1e9/CosmoZParameter::TIME_UNIT_HZ
                << ",\"recorded_mask\":" << raw.GetExtraData().channel_mask
                << ",\"valid_samples\":[";
            const std::vector<uint32_t>& valid = raw.GetExtraData().valid_samples;
            for( size_t i=0; i<valid.size(); i++ )
                hdr << ( i>0 ? "," : "" ) << valid[i];
            hdr << "]";
        }

        std::ostringstream channels, labels, thresholds;
        bool first = true;
        for( unsigned int ch=0; ch<8; ch++ ){
            if( ( mask & (0x1u<<ch) )==0 )
                continue;
            if( !first ){ channels << ","; labels << ","; thresholds << ","; }
            first = false;
            channels << ch;
            if( b<csz.size() && ch<CosmoZParameter::NCHANNEL ){
                const CosmoZChannelParameter& c = csz[b].channel[ch];
                labels << JsonString( c.label );
                if( c.AbsoluteThreshold() )
                    thresholds << c.threshold;
                else
                    thresholds << "null";
                continue;
            }
            labels << JsonString( b<adc.size() ? adc[b].channel_param[ch].label : "" );
            thresholds << ( b<adc.size() ? adc[b].channel_param[ch].threshold : 0 );
        }
        hdr << ",\"channels\":[" << channels.str() << "]"
            << ",\"labels\":[" << labels.str() << "]"
            << ",\"thresholds\":[" << thresholds.str() << "]}";

        // Samples: the board buffer after its 4 header words holds two 12-bit samples per
        // 32-bit word, channel after channel; read as little-endian uint16 this is the
        // [channel][sample] matrix (the same bytes the HDF5 recorder writes).
        size_t nbytes = size_t( nch ) * nsamp * sizeof( uint16_t );
        size_t available = raw.size()*sizeof( uint16_t );
        if( nbytes>available )
            nbytes = available;
        const char* src = reinterpret_cast<const char*>( raw.GetBufferAddr()+4 );
        payload.append( src, nbytes );
        payload.append( size_t( nch )*nsamp*sizeof( uint16_t )-nbytes, '\0' );
    }
    hdr << "]}";

    std::string h = hdr.str();
    std::string msg = "SBEV";
    AppendU32( msg, static_cast<uint32_t>( h.size() ) );
    msg += h;
    msg += payload;
    return msg;
}
