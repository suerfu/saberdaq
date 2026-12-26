#include "CosmoZDAQ.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <sstream>
#include <stdexcept>
#include <unistd.h>

using std::string;

extern "C" CosmoZDAQ* create_CosmoZDAQ( plrsController* c ){ return new CosmoZDAQ( c );}

extern "C" void destroy_CosmoZDAQ( CosmoZDAQ* p ){ delete p;}



CosmoZDAQ::CosmoZDAQ( plrsController* c ) : plrsStateMachine( c ){
    next_addr = -1;
    event_counter = 0;
    total_event_number = 0;
}



CosmoZDAQ::~CosmoZDAQ(){
    FreeBuffers();
}



int CosmoZDAQ::GetNextModuleID(){
    if( next_addr<0 ){
        string path = "/module/"+GetModuleName()+"/";
        string key = cparser->Find( path+"next_module" ) ? "next_module" : "next";
        string next = cparser->Find( path+key ) ? cparser->GetString( path+key ) : "";
        if( next!="" )
            next_addr = ctrl->GetIDByName( next );
        if( next_addr<0 )
            next_addr = ctrl->GetIDByName( GetModuleName() );
    }
    return next_addr;
}



void CosmoZDAQ::Fail( const string& what ){
    Print( "Cosmo-Z: "+what+"\n", ERR );
    SetStatus( ERROR );
}



void CosmoZDAQ::FreeBuffers(){
    void* rdo;
    while( ( rdo = PullFromBuffer() )!=0 )
        delete reinterpret_cast<SaberDAQData*>( rdo );
}



void CosmoZDAQ::Initialize(){

    string path = "/module/"+GetModuleName()+"/";
    for( auto& b : cparser->GetListOfParameters( path+"board" ) ){
        // sub-tables of board0 are listed too; look at the board tables only
        string name = b.first.substr( path.size() );
        if( name.find( '/' )==name.size()-1 && name!="board0/" && cparser->GetBool( b.first+"enable", false ) )
            return Fail( "one module reads one board, "+name+" cannot be enabled: use board0" );
    }
    if( !cparser->GetBool( path+"board0/enable", false ) )
        return Fail( "no enabled board: set enable = true in [module."+GetModuleName()+".board0]" );

    param = CosmoZParameter();
    string error = param.SetParamFromConfig( cparser, path+"board0/" );
    if( error!="" )
        return Fail( "configuration: "+error );

    string where = param.connection=="serial" ? param.serial_device
                 : param.connection=="local" ? string( "this computer" ) : param.host;
    Print( "Connecting to "+where+" ("+param.driver+" via "+param.connection+")\n", INFO );
    try{
        device = CosmoZDevice::Create( param );
        device->Connect();
        param.fpga_version = device->FPGAVersion();
        Print( "Connected. FPGA version "+param.fpga_version+"\n", INFO );
    }
    catch( const std::exception& e ){
        device.reset();
        Fail( e.what() );
    }
}



void CosmoZDAQ::Configure(){

    if( !device )
        return Fail( "not connected" );

    bool found = false;
    int n = cparser->GetInt( "/cmdl/event", &found );
    if( !found )
        n = cparser->GetInt( "/cmdl/e", &found );
    total_event_number = found && n>0 ? n : 0;
    event_counter = 0;
    pending.clear();
    length_reported = false;
    next_addr = -1;

    try{
        device->Configure();
    }
    catch( const std::exception& e ){
        return Fail( e.what() );
    }

    std::ostringstream ss;
    ss << ( param.mode==CosmoZParameter::EVENT ? "Event" : "Scope" ) << " mode, " << param.GetNChannelEnabled()
       << " channel(s), " << param.GetSamples() << " samples at " << param.sampling_mhz << " MHz\n";
    Print( ss.str(), INFO );

    // As SaberDAQ: one template event for the next module, and the pool of buffers.
    SaberDAQData* header = new SaberDAQData();
    header->AddCosmoZBoard( param );
    header->SetTimeStamp( ctrl->GetTimeStamp() );
    PushToBuffer( GetNextModuleID(), header );

    // Long records need fewer buffers: stay below about 256 MB.
    int nbuff = std::max( 4, std::min( int( NBUFF ), int( ( 256u<<20 )/param.GetTotalSizeInByte() ) ) );
    int self = ctrl->GetIDByName( GetModuleName() );
    for( int i=0; i<nbuff-1; i++ ){
        SaberDAQData* d = new SaberDAQData();
        d->AddCosmoZBoard( param );
        PushToBuffer( self, d );
    }
}



void CosmoZDAQ::Deconfigure(){
    try{
        if( device )
            device->StopDAC();
    }
    catch( const std::exception& e ){
        Print( string( "Cosmo-Z: DAC output not switched off: " )+e.what()+"\n", ERR );
    }
    pending.clear();
    FreeBuffers();
}



void CosmoZDAQ::Deinitialize(){
    device.reset();
}



void CosmoZDAQ::PreRun(){
    last_monitor = std::chrono::steady_clock::now();
    last_auto = last_monitor-std::chrono::milliseconds( param.auto_period_ms );
}



void CosmoZDAQ::Run(){

    if( GetStatus()==ERROR || !device || ( total_event_number>0 && event_counter>=total_event_number ) ){
        usleep( 1000 );
        return;
    }

    // Deliver what was read before asking the board for more.
    if( !pending.empty() ){
        if( !SendOne() )
            usleep( 100 );      // all buffers are in use by the recorder
        return;
    }

    std::chrono::steady_clock::time_point now = std::chrono::steady_clock::now();
    if( param.auto_trigger ){
        if( now-last_auto<std::chrono::milliseconds( param.auto_period_ms ) ){
            usleep( 200 );
            return;
        }
        last_auto = now;
    }

    try{
        if( param.monitor_interval_s>0 && now-last_monitor>std::chrono::seconds( param.monitor_interval_s ) ){
            last_monitor = now;
            Print( "Status: "+device->Status()+"\n", INFO );
        }
        std::vector<CosmoZWaveform> batch;
        if( device->Acquire( batch ) )
            Queue( batch );
        string warnings = device->TakeWarnings();
        if( warnings!="" )
            Print( warnings, ERR );
    }
    catch( const std::exception& e ){
        Fail( e.what() );
    }
}



void CosmoZDAQ::Queue( std::vector<CosmoZWaveform>& batch ){

    // time stamps are 48 bits wide: the difference is taken modulo 2^48
    auto after = []( uint64_t a, uint64_t b ){ return ( a-b ) & 0xffffffffffffull; };

    if( param.mode==CosmoZParameter::EVENT && !batch.empty() ){
        uint64_t origin = batch.front().time48-( 1ull<<47 );
        std::stable_sort( batch.begin(), batch.end(), [&]( const CosmoZWaveform& a, const CosmoZWaveform& b ){
            return after( a.time48, origin )<after( b.time48, origin );
        } );
    }

    const double window = param.coincidence_ns*1e-9*CosmoZParameter::TIME_UNIT_HZ;
    uint32_t seen = 0;      // channels already in the last event
    for( size_t i=0; i<batch.size(); i++ ){
        CosmoZWaveform& w = batch[i];
        if( ( w.chmask & ~param.GetChannelMask() )!=0 )
            throw std::runtime_error( "received a channel that is not enabled" );
        if( w.nsamples!=param.GetSamples() && !length_reported ){
            length_reported = true;
            std::ostringstream ss;
            ss << "WARNING: records have " << w.nsamples << " samples, configured are " << param.GetSamples()
               << "; shorter ones are padded with 0 (see valid_samples), longer ones cut\n";
            Print( ss.str(), ERR );
        }
        bool merge = i>0 && param.mode==CosmoZParameter::EVENT && ( seen & w.chmask )==0
                     && after( w.time48, pending.back().front().time48 )<=window;
        if( !merge ){
            pending.push_back( std::vector<CosmoZWaveform>() );
            seen = 0;
        }
        seen |= w.chmask;
        pending.back().push_back( std::move( w ) );
    }
}



bool CosmoZDAQ::SendOne(){

    void* rdo = PullFromBuffer();
    if( rdo==0 )
        return false;
    SaberDAQData* data = reinterpret_cast<SaberDAQData*>( rdo );
    if( data->IsHeader() ){     // closing header of a previous run coming back
        delete data;
        return false;
    }

    data->SetTimeStamp( ctrl->GetTimeStamp() );
    data->SetEventIndex( event_counter );
    Fill( data, pending.front() );
    pending.pop_front();
    PushToBuffer( GetNextModuleID(), data );

    ++event_counter;
    if( total_event_number>0 && event_counter==total_event_number ){
        PushCommand( 0, "max-evt" );
        Print( "Maximum event number reached.\n", INFO );
    }
    return true;
}



void CosmoZDAQ::Fill( SaberDAQData* data, const std::vector<CosmoZWaveform>& ev ){

    SaberBoardRawData& raw = (*data)[0];
    const uint32_t mask = param.GetChannelMask();
    const size_t nsamp = param.GetSamples();
    const size_t nch = param.GetNChannelEnabled();
    const uint64_t time = ev.front().time_valid ? ev.front().time48 : 0;

    // four header words laid out as those of the V1720
    uint32_t* w = raw.GetBufferAddr();
    w[0] = 0xa0000000u | ( ( raw.bytes()/4 ) & 0x0fffffffu );
    w[1] = mask;
    w[2] = event_counter & 0xffffffu;
    w[3] = time & 0xffffffffu;

    SaberBoardExtraData extra;
    extra.valid = true;
    extra.event_counter = event_counter;
    extra.time_valid = ev.front().time_valid;
    extra.time_tag = time;
    extra.pulse_info = ev.front().pulse_info;
    extra.valid_samples.assign( nch, 0 );
    if( extra.pulse_info ){
        extra.pulse_height.assign( nch, 0 );
        extra.pulse_area.assign( nch, 0 );
        extra.pedestal.assign( nch, 0 );
        extra.trigger_length.assign( nch, 0 );
    }

    // Channels that did not fire in event mode, and samples beyond a short record, are zero.
    uint16_t* out = reinterpret_cast<uint16_t*>( w+4 );
    std::memset( out, 0, nch*nsamp*sizeof( uint16_t ) );
    for( const CosmoZWaveform& c : ev ){
        size_t in_row = 0, row = 0;
        for( int ch=0; ch<CosmoZParameter::NCHANNEL; ch++ ){
            if( c.chmask & ( 1u<<ch ) ){
                size_t n = std::min<size_t>( nsamp, c.nsamples );
                std::copy_n( c.samples.begin()+in_row*c.nsamples, n, out+row*nsamp );
                extra.channel_mask |= 1u<<ch;
                extra.valid_samples[row] = n;
                if( extra.pulse_info ){
                    extra.pulse_height[row] = c.height;
                    extra.pulse_area[row] = c.area;
                    extra.pedestal[row] = c.pedestal;
                    extra.trigger_length[row] = c.trigger_length;
                }
                ++in_row;
            }
            row += ( mask>>ch )&1;
        }
    }
    raw.SetExtraData( extra );
}



void CosmoZDAQ::PostRun(){
    if( !pending.empty() ){
        std::ostringstream ss;
        ss << pending.size() << " event(s) read from the board after the end of the run are discarded.\n";
        Print( ss.str(), DETAIL );
        pending.clear();
    }
    // Mark the end of the run for the recorders, as SaberDAQ does.
    SaberDAQData* evt = new SaberDAQData();
    evt->SetTimeStamp( ctrl->GetTimeStamp() );
    PushToBuffer( GetNextModuleID(), evt );
}
