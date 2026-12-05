# Finds HDF5 with C++ support and defines the interface target saberdaq_hdf5.
# Shared by the top-level CMakeLists.txt and a standalone build of h5manager/.
#
# By default the HDF Group build in /usr/local/HDF_Group/HDF5/<version> is used (C++ support
# is not always enabled in distribution packages); set SABERDAQ_HDF5_ROOT to another prefix.

if(TARGET saberdaq_hdf5)
    return()
endif()

set(SABERDAQ_HDF5_ROOT "/usr/local/HDF_Group/HDF5/1.14.6" CACHE PATH "HDF5 installation prefix (built with C++ support)")

find_path(HDF5_CXX_INCLUDE_DIR H5Cpp.h HINTS ${SABERDAQ_HDF5_ROOT}/include NO_DEFAULT_PATH)
find_path(HDF5_CXX_INCLUDE_DIR H5Cpp.h PATH_SUFFIXES hdf5/serial)
if(NOT HDF5_CXX_INCLUDE_DIR)
    message(FATAL_ERROR "H5Cpp.h not found; set -DSABERDAQ_HDF5_ROOT=<HDF5 prefix>")
endif()

set(_saberdaq_hdf5_libs)
foreach(lib hdf5_cpp hdf5_hl hdf5)
    find_library(HDF5_${lib}_LIBRARY ${lib} HINTS ${SABERDAQ_HDF5_ROOT}/lib NO_DEFAULT_PATH)
    find_library(HDF5_${lib}_LIBRARY ${lib} PATH_SUFFIXES hdf5/serial)
    if(NOT HDF5_${lib}_LIBRARY)
        message(FATAL_ERROR "HDF5 library ${lib} not found; set -DSABERDAQ_HDF5_ROOT=<HDF5 prefix>")
    endif()
    list(APPEND _saberdaq_hdf5_libs ${HDF5_${lib}_LIBRARY})
endforeach()
message(STATUS "HDF5: ${HDF5_CXX_INCLUDE_DIR}")

add_library(saberdaq_hdf5 INTERFACE)
target_include_directories(saberdaq_hdf5 INTERFACE ${HDF5_CXX_INCLUDE_DIR})
target_link_libraries(saberdaq_hdf5 INTERFACE ${_saberdaq_hdf5_libs})
