cmake_minimum_required(VERSION 3.14)
project(saberdaq LANGUAGES CXX)

include(GNUInstallDirs)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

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

# HDF5 with C++ support, by default the HDF Group build in /usr/local/HDF_Group.
set(SABERDAQ_HDF5_ROOT "/usr/local/HDF_Group/HDF5/1.14.6" CACHE PATH "HDF5 installation prefix (built with C++ support)")
find_path(HDF5_CXX_INCLUDE_DIR H5Cpp.h HINTS ${SABERDAQ_HDF5_ROOT}/include NO_DEFAULT_PATH)
find_path(HDF5_CXX_INCLUDE_DIR H5Cpp.h PATH_SUFFIXES hdf5/serial)
foreach(lib hdf5 hdf5_cpp hdf5_hl)
    find_library(HDF5_${lib}_LIBRARY ${lib} HINTS ${SABERDAQ_HDF5_ROOT}/lib NO_DEFAULT_PATH)
    find_library(HDF5_${lib}_LIBRARY ${lib} PATH_SUFFIXES hdf5/serial)
    if(NOT HDF5_${lib}_LIBRARY)
        message(FATAL_ERROR "HDF5 library ${lib} not found; set -DSABERDAQ_HDF5_ROOT=<HDF5 prefix>")
    endif()
    list(APPEND HDF5_CXX_LIBRARIES ${HDF5_${lib}_LIBRARY})
endforeach()
if(NOT HDF5_CXX_INCLUDE_DIR)
    message(FATAL_ERROR "H5Cpp.h not found; set -DSABERDAQ_HDF5_ROOT=<HDF5 prefix>")
endif()
message(STATUS "HDF5: ${HDF5_CXX_INCLUDE_DIR}")


#------- library ------------------------------------------------------------------
# Real-time graphics and the event viewer are Python programs (see python/); the
# SaberGraphics module only streams events to them, so ROOT is no longer needed.

file(GLOB SABERDAQ_SOURCES CONFIGURE_DEPENDS
    "${PROJECT_SOURCE_DIR}/src/*.cpp"
    "${PROJECT_SOURCE_DIR}/h5manager/src/*.cpp"
)

add_library(saberdaq SHARED ${SABERDAQ_SOURCES})
target_include_directories(saberdaq PUBLIC
    $<BUILD_INTERFACE:${PROJECT_SOURCE_DIR}/include>
    $<BUILD_INTERFACE:${PROJECT_SOURCE_DIR}/h5manager/include>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}/saberdaq>
    ${CAENVME_INCLUDE_DIR}
    ${HDF5_CXX_INCLUDE_DIR}
)
target_compile_options(saberdaq PRIVATE -Wall)
target_link_libraries(saberdaq PUBLIC
    polaris::polaris
    ${CAENVME_LIBRARY}
    ${HDF5_CXX_LIBRARIES}
)

# The configuration files load the module as ./lib/libsaberdaq.so (relative to the
# saberdaq directory), so the library is also placed there.
set(SABERDAQ_LIB_DIR "${PROJECT_SOURCE_DIR}/lib" CACHE PATH "Where the built libsaberdaq.so is placed")
set_target_properties(saberdaq PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY ${SABERDAQ_LIB_DIR}
    INSTALL_RPATH_USE_LINK_PATH ON
)


#------- installation -------------------------------------------------------------

install(TARGETS saberdaq LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR})
install(DIRECTORY include/ h5manager/include/ DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}/saberdaq)
install(PROGRAMS
    python/saberdaq-monitor.py
    python/saberdaq-viewer.py
    DESTINATION ${CMAKE_INSTALL_BINDIR})
install(DIRECTORY python/saberview DESTINATION ${CMAKE_INSTALL_BINDIR}
    PATTERN "__pycache__" EXCLUDE)
