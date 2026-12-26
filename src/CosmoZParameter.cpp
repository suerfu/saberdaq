#include "CosmoZParameter.h"

#include <algorithm>
#include <cmath>
#include <set>
#include <sstream>

using std::string;

namespace {

bool OneOf( const string& s, const std::set<string>& allowed ){ return allowed.count( s )>0; }

// GetString with a default logs an error for every parameter left out.
string Str( ConfigParser* p, const string& key, const string& def ){
    return p->Find( key ) ? p->GetString( key ) : def;
}

// Values that end up on a command line of the board: nothing a shell would interpret.
bool Plain( const string& s ){
    return s.find_first_not_of( "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 _-+=.,:/" )==string::npos;
}

}


string CosmoZParameter::SetParamFromConfig( ConfigParser* p, const string& dir ){

    std::ostringstream err;

    // connection
    driver        = Str( p, dir+"driver", driver );
    connection    = Str( p, dir+"connect_via", connection );
    host          = Str( p, dir+"host", host );
    port          = p->GetInt( dir+"port", port );
    ssh_user      = Str( p, dir+"ssh_user", ssh_user );
    ssh_key       = Str( p, dir+"ssh_key", ssh_key );
    ssh_port      = p->GetInt( dir+"ssh_port", ssh_port );
    serial_device = Str( p, dir+"serial_device", serial_device );
    serial_baud   = p->GetInt( dir+"serial_baud", serial_baud );
    agent_path    = Str( p, dir+"agent_path", agent_path );
    console_path  = Str( p, dir+"console_path", console_path );
    data_dir      = Str( p, dir+"data_dir", data_dir );

    if( !OneOf( driver, { "agent", "console" } ) )
        return "driver must be \"agent\" or \"console\", not \""+driver+"\"";
    if( !OneOf( connection, { "tcp", "ssh", "serial", "local" } ) )
        return "connect_via must be \"tcp\", \"ssh\", \"serial\" or \"local\", not \""+connection+"\"";
    if( driver=="console" && connection=="tcp" )
        return "driver \"console\" needs connect_via \"ssh\", \"serial\" or \"local\"";
    if( host.empty() || host[0]=='-' || ssh_user.empty() || ssh_user[0]=='-' )
        return "invalid host or ssh_user";
    for( const string& s : { agent_path, console_path, data_dir } )
        if( !Plain( s ) || s.find( ' ' )!=string::npos )
            return "unsupported characters in path \""+s+"\"";

    // acquisition
    string m = Str( p, dir+"mode", "scope" );
    if( !OneOf( m, { "scope", "event" } ) )
        return "mode must be \"scope\" or \"event\", not \""+m+"\"";
    mode = m=="event" ? EVENT : SCOPE;

    sampling_mhz = p->GetInt( dir+"sampling_rate_mhz", sampling_mhz );
    if( !std::set<int>{ 1, 2, 4, 5, 8, 10, 16, 20, 25, 40, 50, 80, 100, 125 }.count( sampling_mhz ) )
        return "sampling_rate_mhz must be one of 1 2 4 5 8 10 16 20 25 40 50 80 100 125";

    double pre  = p->GetDouble( dir+"pre_trigger_window_us", 1. );
    double post = p->GetDouble( dir+"post_trigger_window_us", 4. );
    if( !( pre>=0 ) || !( post>0 ) || ( pre+post )*sampling_mhz>1e7 )
        return "pre/post_trigger_window_us must be positive and at most 10 million samples";
    pre_trig_sample  = std::lround( pre*sampling_mhz );
    post_trig_sample = std::max( 1L, std::lround( post*sampling_mhz ) );
    post_trig_sample += GetSamples()%2;
    if( mode==EVENT && GetSamples()>8010 ){
        err << "event mode records at most 8010 samples (998 without the long-event FPGA option), not " << GetSamples();
        return err.str();
    }

    sequence           = p->GetInt( dir+"sequence", sequence );
    trigger_timeout_ms = p->GetInt( dir+"trigger_timeout_ms", trigger_timeout_ms );
    event_batch_s      = p->GetInt( dir+"event_batch_s", event_batch_s );
    coincidence_ns     = p->GetDouble( dir+"coincidence_window_ns", coincidence_ns );
    monitor_interval_s = p->GetInt( dir+"monitor_interval_s", monitor_interval_s );
    if( sequence<1 )
        return "sequence must be at least 1";
    // The controller waits only a few seconds for modules to follow a state change.
    if( trigger_timeout_ms<1 || trigger_timeout_ms>3000 )
        return "trigger_timeout_ms must be between 1 and 3000";
    if( event_batch_s<1 || event_batch_s>3 )
        return "event_batch_s must be between 1 and 3";

    // trigger
    string trig = Str( p, dir+"trigger", "normal" );
    if( !OneOf( trig, { "normal", "auto" } ) )
        return "trigger must be \"normal\" or \"auto\", not \""+trig+"\"";
    auto_trigger   = trig=="auto";
    auto_period_ms = p->GetInt( dir+"auto_period_ms", auto_period_ms );
    if( auto_trigger && mode==EVENT )
        return "trigger = \"auto\" is available in scope mode only";

    string logic = Str( p, dir+"trigger_logic", "or" );
    if( !OneOf( logic, { "or", "and" } ) )
        return "trigger_logic must be \"or\" or \"and\", not \""+logic+"\"";
    trigger_or = logic=="or";

    bool any_trigger = false;
    for( int i=0; i<NEXTTRIG; i++ ){
        string key = "external_trigger"+std::to_string( i+1 );
        ext_trigger[i] = Str( p, dir+key, "off" );
        if( !OneOf( ext_trigger[i], { "off", "rise", "fall", "high" } ) )
            return key+" must be \"off\", \"rise\", \"fall\" or \"high\", not \""+ext_trigger[i]+"\"";
        any_trigger = any_trigger || ext_trigger[i]!="off";
    }

    // channels: defaults from "channel*", then the channel's own table
    bool polarity_known = false;
    for( int i=0; i<NCHANNEL; i++ ){
        CosmoZChannelParameter& c = channel[i];
        c.label = "CH"+std::to_string( i+1 );
        string own = "channel"+std::to_string( i );
        for( const string& ch : { dir+"channel*/", dir+own+"/" } ){
            c.enable       = p->GetBool( ch+"enable", c.enable );
            c.label        = Str( p, ch+"label", c.label );
            c.trigger_type = Str( p, ch+"trigger_type", c.trigger_type );
            c.global_event = p->GetBool( ch+"event_on_global_trigger", c.global_event );
            if( !OneOf( c.trigger_type, { "off", "upper", "lower", "rise", "fall", "cross", "discri", "linkage" } ) )
                return own+": unknown trigger_type \""+c.trigger_type+"\"";
            if( p->Find( ch+"threshold" ) )
                c.threshold = p->GetInt( ch+"threshold", c.threshold );
            else if( p->Find( ch+"threshold_volt" ) ){      // full scale is -0.5 V ... +0.5 V
                double v = p->GetDouble( ch+"threshold_volt", 0. );
                c.threshold = std::lround( ( c.trigger_type=="discri" ? v : v+0.5 )*( 1<<ADC_BITS ) );
            }
        }
        if( c.trigger_type!="off" && c.trigger_type!="linkage"
            && ( c.threshold<0 || c.threshold>=( 1<<ADC_BITS ) ) ){
            err << own << ": threshold " << c.threshold << " is outside the ADC range 0-" << ( 1<<ADC_BITS )-1;
            return err.str();
        }
        if( mode==EVENT && c.enable && c.trigger_type=="off" && !c.global_event )
            return own+": in event mode every enabled channel needs a trigger_type (\"linkage\" follows the others)";
        any_trigger = any_trigger || OneOf( c.trigger_type, { "upper", "lower", "rise", "fall", "cross", "discri" } );
        if( !polarity_known && OneOf( c.trigger_type, { "upper", "lower", "rise", "fall", "discri" } ) ){
            trig_over_threshold = c.trigger_type=="upper" || c.trigger_type=="rise";
            polarity_known = true;
        }
    }
    trig_over_threshold = p->GetBool( dir+"trigger_over_threshold", trig_over_threshold );

    if( GetChannelMask()==0 )
        return "no channel is enabled";
    if( !auto_trigger && !any_trigger )
        return "no trigger source: set a channel's trigger_type, external_triggerN, or trigger = \"auto\"";
    if( mode==SCOPE && uint64_t( 2 )*GetNChannelEnabled()*GetSamples()*sequence>( 256u<<20 ) )
        return "one transfer (channels x samples x sequence) must stay below 256 MB";

    // DAC outputs
    for( int i=0; i<NDAC; i++ ){
        string name = "dac"+std::to_string( i+1 );
        string d = dir+name+"/";
        dac[i].enable = p->GetBool( d+"enable", false );
        dac[i].func   = Str( p, d+"func", dac[i].func );
        dac[i].freq   = p->GetDouble( d+"freq_hz", dac[i].freq );
        dac[i].ampl   = p->GetDouble( d+"amplitude_v", dac[i].ampl );
        dac[i].offset = p->GetDouble( d+"offset_v", dac[i].offset );
        dac[i].duty   = p->GetDouble( d+"duty_percent", dac[i].duty );
        dac[i].load   = p->GetDouble( d+"load_ohm", dac[i].load );
        if( !OneOf( dac[i].func, { "sin", "squ", "ramp", "saw", "pulse", "dc", "noise" } ) )
            return name+": unknown func \""+dac[i].func+"\"";
        if( std::fabs( dac[i].ampl )+std::fabs( dac[i].offset )>0.5 )
            return name+": |amplitude_v| + |offset_v| must not exceed 0.5 V";
    }

    if( p->Find( dir+"setup_commands" ) )
        setup_commands = p->GetStrArray( dir+"setup_commands" );
    for( const string& s : setup_commands )
        if( !Plain( s ) )
            return "unsupported characters in setup command \""+s+"\"";

    return "";
}


uint32_t CosmoZParameter::GetChannelMask() const {
    uint32_t mask = 0;
    for( int i=0; i<NCHANNEL; i++ )
        mask |= channel[i].enable ? 1u<<i : 0u;
    return mask;
}


unsigned int CosmoZParameter::GetNChannelEnabled() const {
    unsigned int n = 0;
    for( int i=0; i<NCHANNEL; i++ )
        n += channel[i].enable;
    return n;
}


// Attributes shared with the V1720 keep its names, so that analysis code works for both.
void CosmoZParameter::ExportHDF5( H5FileManager* h5man, unsigned int board_index ) const {

    if( !h5man->IsFileOpen() )
        return;

    const string board = "/adc_"+std::to_string( board_index );
    h5man->OpenGroup( board );

    h5man->AddAttribute( board, "board_model", string( "COSMOZ_MINI" ) );
    h5man->AddAttribute( board, "board_index", uint32_t( board_index ) );
    h5man->AddAttribute( board, "board_address", host );
    h5man->AddAttribute( board, "board_connection", driver+"/"+connection );
    h5man->AddAttribute( board, "board_fw_version", fpga_version );
    h5man->AddAttribute( board, "board_run_mode", string( mode==EVENT ? "EVENT" : "SCOPE" ) );
    h5man->AddAttribute( board, "board_sampling_rate", float( sampling_mhz*1e6 ) );
    h5man->AddAttribute( board, "board_adc_bits", uint32_t( ADC_BITS ) );
    h5man->AddAttribute( board, "board_time_tag_rate", float( TIME_UNIT_HZ ) );

    h5man->AddAttribute( board, "channel_enable_mask", GetChannelMask() );
    h5man->AddAttribute( board, "channel_nb_enabled", GetNChannelEnabled() );

    h5man->AddAttribute( board, "nb_samples", GetSamples() );
    h5man->AddAttribute( board, "nb_pre_trigger_sample", pre_trig_sample );
    h5man->AddAttribute( board, "nb_post_trigger_sample", post_trig_sample );

    bool ext = false;
    std::vector<string> ext_types;
    for( const string& t : ext_trigger ){
        ext = ext || t!="off";
        ext_types.push_back( t );
    }
    h5man->AddAttribute( board, "trigger_ext_enable", uint32_t( ext ) );
    h5man->AddAttribute( board, "trigger_ext_type", ext_types );
    h5man->AddAttribute( board, "trigger_sw_enable", uint32_t( auto_trigger ) );
    h5man->AddAttribute( board, "trigger_logic", string( trigger_or ? "OR" : "AND" ) );
    h5man->AddAttribute( board, "trigger_polarity", uint32_t( trig_over_threshold ) );

    std::vector<unsigned int> index, threshold, local;
    std::vector<string> label, type;
    uint32_t local_mask = 0;
    for( int i=0; i<NCHANNEL; i++ ){
        bool on = channel[i].trigger_type!="off";
        local_mask |= on ? 1u<<i : 0u;
        if( !channel[i].enable )
            continue;
        index.push_back( i );
        label.push_back( channel[i].label );
        threshold.push_back( channel[i].threshold );
        type.push_back( channel[i].trigger_type );
        local.push_back( on );
    }
    h5man->AddAttribute( board, "trigger_loc_enable", local_mask );
    h5man->AddAttribute( board, "channel_index", index );
    h5man->AddAttribute( board, "channel_label", label );
    h5man->AddAttribute( board, "channel_threshold", threshold );
    h5man->AddAttribute( board, "channel_trigger_type", type );
    h5man->AddAttribute( board, "channel_trigger_loc_enable", local );
}
