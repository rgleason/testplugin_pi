#!/bin/bash

# "tp-copy.sh" Local TP Frontend2 Template to local Plugin
# Source Folder:        ../src/testplugin_pi
# Destination Folder:   ../src/[plugin_pi]
# Script Location:      ../src/[plugin_pi] - Execute from here
# Put this script in the Plugin Folder and execute it.

echo "Start script to copy Template Folders"
read -p "Press [Enter] to continue..."
echo "."
mkdir -p ./.circleci ./build-deps ./buildosx ./ci/extras ./ci/tests ./ci/catalogue ./cmake ./mingw ./msvc
cp -r ../testplugin_pi/.circleci/* ./.circleci/
cp -r ../testplugin_pi/build-deps/* ./build-deps/
cp -r ../testplugin_pi/buildosx/* ./buildosx/
cp ../testplugin_pi/ci/* ./ci/
cp ../testplugin_pi/ci/extras/circleci-build-flatpak_extra_libs.txt ./ci/extras/
# Release pipeline (ci/ADDING-TO-A-PLUGIN.md): its tests and the pinned catalogue schema
cp -r ../testplugin_pi/ci/tests/* ./ci/tests/
cp -r ../testplugin_pi/ci/catalogue/* ./ci/catalogue/
# The plugin's identity now comes from CMakeLists.txt; remove the old identity file
rm -f ./ci/publication.json
cp -r ../testplugin_pi/cmake/* ./cmake/
cp -r ../testplugin_pi/mingw/* ./mingw/
cp -r ../testplugin_pi/msvc/* ./msvc/
echo "Template Folders are copied"
echo "."
echo "Start script to copy Template files."
read -p "Press [Enter] to continue..."
echo "."
cp ../testplugin_pi/.clang-format ./
cp ../testplugin_pi/.cmake-format.yaml ./
cp ../testplugin_pi/.editorconfig ./
# Keep a plugin's own .gitattributes
[ -f ./.gitattributes ] || cp ../testplugin_pi/.gitattributes ./
cp ../testplugin_pi/.gitignore ./
cp ../testplugin_pi/build-local-package-example.sh ./
cp ../testplugin_pi/bldwin.bat ./
cp ../testplugin_pi/bldwin.sh ./
cp ../testplugin_pi/bldwin64.bat ./
cp ../testplugin_pi/bldwin64.sh ./
cp ../testplugin_pi/mod-add-new.bat ./
cp ../testplugin_pi/mod-add-new.sh ./
cp ../testplugin_pi/mod-rm+add.bat ./
cp ../testplugin_pi/mod-update.bat ./
cp ../testplugin_pi/mod-update.sh ./
cp ../testplugin_pi/tp-add.bat ./
cp ../testplugin_pi/tp-add.sh ./
cp ../testplugin_pi/run-circleci-local.txt ./
echo "Template Files are copied"
echo "."
echo "Template files are copied."
echo "."
echo "Git status lists the files changed."
echo "If it looks ok, execute add-files.sh"
read -p "Press [Enter] to continue..."
git status
echo "."
echo "."
echo "-----------------------------------------"
echo "Check and Compare CMakeLists.txt"
echo "-----------------------------------------"
echo "CMakeLists.txt needs to be compared and updated."
read -p "Press [Enter] to continue..."
echo "Update the submodule if needed 'submod-up.sh'"
echo "."
echo "Then Commit the changes"
echo "$ git add"
echo "$ git commit -am (version) + TP (version)"
echo "$ git tag v[version]"
echo "$ git push --tags origin master"
