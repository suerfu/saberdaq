# H5FileManager: utility class for writing HDF5 files, used by SaberHDF5Recorder.
#
# Built as part of saberdaq. It can also be built on its own, e.g. to try the examples:
#
#     cmake -S h5manager -B h5manager/build [-DSABERDAQ_HDF5_ROOT=<HDF5 prefix>]
#     cmake --build h5manager/build
#     cd h5manager/build && ./h5manager_demo     # writes demo.hdf5
#
# Examples (test/demo.cpp, test/test_hdf5.cpp) are built when H5MANAGER_BUILD_EXAMPLES is ON
# (default: ON standalone, and follows SABERDAQ_BUILD_EXAMPLES inside saberdaq).

cmake_minimum_required(VERSION 3.14)
project(h5manager LANGUAGES CXX)

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)     # standalone
    set(CMAKE_CXX_STANDARD 17)
    set(CMAKE_CXX_STANDARD_REQUIRED ON)
    include(${CMAKE_CURRENT_SOURCE_DIR}/../cmake/saberdaq_hdf5.cmake)
    option(H5MANAGER_BUILD_EXAMPLES "Build the H5FileManager examples" ON)
    enable_testing()
else()
    option(H5MANAGER_BUILD_EXAMPLES "Build the H5FileManager examples" ${SABERDAQ_BUILD_EXAMPLES})
endif()

add_library(h5manager STATIC src/H5FileManager.cpp)
set_target_properties(h5manager PROPERTIES POSITION_INDEPENDENT_CODE ON)   # linked into libsaberdaq.so
target_include_directories(h5manager PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
)
target_link_libraries(h5manager PUBLIC saberdaq_hdf5)
target_compile_options(h5manager PRIVATE -Wall)

if(H5MANAGER_BUILD_EXAMPLES)
    # Each example writes an HDF5 file into the current directory.
    foreach(example demo test_hdf5)
        add_executable(h5manager_${example} test/${example}.cpp)
        target_link_libraries(h5manager_${example} PRIVATE h5manager)
        add_test(NAME h5manager_${example} COMMAND h5manager_${example}
                 WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR})
    endforeach()
endif()
