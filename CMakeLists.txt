cmake_minimum_required(VERSION 3.14)
project(saberdaq LANGUAGES CXX)

include(GNUInstallDirs)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

option(SABERDAQ_BUILD_EXAMPLES "Build the h5manager examples" ON)
option(SABERDAQ_BUILD_TESTS "Build and register the tests (ctest)" ON)
if(SABERDAQ_BUILD_TESTS)
    enable_testing()
endif()

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE RelWithDebInfo CACHE STRING "Build type" FORCE)
endif()


#------- dependencies -------------------------------------------------------------

# polaris >= 1.1.3 (TOML configuration). Point CMAKE_PREFIX_PATH at its install prefix
# if it is not installed in a standard location.
find_package(polaris 1.1.3 CONFIG)
if(NOT polaris_FOUND)
    message(FATAL_ERROR
        "polaris 1.1.3 or newer (with TOML configuration support) was not found.\n"
        "Install it from https://github.com/suerfu/polaris (cmake --install), or pass "
        "-DCMAKE_PREFIX_PATH=<polaris install prefix>.")
endif()

# CAEN VME library
find_path(CAENVME_INCLUDE_DIR CAENVMElib.h)
find_library(CAENVME_LIBRARY CAENVME)
if(NOT CAENVME_INCLUDE_DIR OR NOT CAENVME_LIBRARY)
    message(FATAL_ERROR "CAENVMElib not found (CAENVMElib.h / libCAENVME.so)")
endif()

# HDF5 with C++ support (SABERDAQ_HDF5_ROOT), as target saberdaq_hdf5
include(${PROJECT_SOURCE_DIR}/cmake/saberdaq_hdf5.cmake)


#------- library ------------------------------------------------------------------
# Real-time graphics and the event viewer are Python programs (see python/); the
# SaberGraphics module only streams events to them, so ROOT is no longer needed.

# HDF5 file manager (static library) and its examples
add_subdirectory(h5manager)

file(GLOB SABERDAQ_SOURCES CONFIGURE_DEPENDS "${PROJECT_SOURCE_DIR}/src/*.cpp")

add_library(saberdaq SHARED ${SABERDAQ_SOURCES})
target_include_directories(saberdaq PUBLIC
    $<BUILD_INTERFACE:${PROJECT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}/saberdaq>
    ${CAENVME_INCLUDE_DIR}
)
target_compile_options(saberdaq PRIVATE -Wall)
target_link_libraries(saberdaq PUBLIC
    polaris::polaris
    ${CAENVME_LIBRARY}
    h5manager
)

# The configuration files load the module as ./lib/libsaberdaq.so (relative to the
# saberdaq directory), so the library is also placed there.
set(SABERDAQ_LIB_DIR "${PROJECT_SOURCE_DIR}/lib" CACHE PATH "Where the built libsaberdaq.so is placed")
set_target_properties(saberdaq PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY ${SABERDAQ_LIB_DIR}
    INSTALL_RPATH_USE_LINK_PATH ON
)


#------- tests --------------------------------------------------------------------

if(SABERDAQ_BUILD_TESTS)
    # Cosmo-Z board agent built against a simulated vendor API (cosmoz/sim), used by the tests
    # and by cfg/cosmoz_sim.toml. The real agent is compiled on the board, see README.md.
    add_executable(cszagent-sim cosmoz/cszagent.cpp)
    target_include_directories(cszagent-sim PRIVATE cosmoz/sim include)
    set_target_properties(cszagent-sim PROPERTIES RUNTIME_OUTPUT_DIRECTORY ${SABERDAQ_LIB_DIR})

    add_executable(test_cosmoz test/test_cosmoz.cpp)
    target_link_libraries(test_cosmoz PRIVATE saberdaq)
    foreach(case parser agent console serial config)
        add_test(NAME cosmoz_${case} COMMAND test_cosmoz ${case}
                 $<TARGET_FILE:cszagent-sim> ${PROJECT_SOURCE_DIR}/cosmoz/sim/fake_cosmoz_elf.py)
    endforeach()

    find_package(Python3 COMPONENTS Interpreter QUIET)
    if(Python3_FOUND)
        add_test(NAME saberview COMMAND ${Python3_EXECUTABLE} ${PROJECT_SOURCE_DIR}/python/test_saberview.py)
    endif()
endif()


#------- installation -------------------------------------------------------------

install(TARGETS saberdaq LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR})
install(DIRECTORY include/ h5manager/include/ DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}/saberdaq)
install(PROGRAMS
    python/saberdaq-monitor.py
    python/saberdaq-viewer.py
    python/saberdaq-fft.py
    DESTINATION ${CMAKE_INSTALL_BINDIR})
install(DIRECTORY python/saberview DESTINATION ${CMAKE_INSTALL_BINDIR}
    PATTERN "__pycache__" EXCLUDE)
