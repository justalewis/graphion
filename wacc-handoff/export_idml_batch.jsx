/*
 * export_idml_batch.jsx
 *
 * Batch-export IDML plus linked images from a folder of InDesign books.
 *
 * Walks an input folder recursively, finds every .indd, opens each one,
 * exports IDML into a mirrored output folder, and copies the book's
 * linked images into a Links subfolder next to the IDML. The book is
 * closed without saving so nothing on the input side is touched.
 *
 * Usage (see wacc-batch-export-directions.docx for the full write-up):
 *     1. Open Adobe InDesign.
 *     2. Window > Utilities > Scripts; right-click User > Reveal in
 *        Finder / Explorer; drop this file in.
 *     3. Double-click the file in the Scripts panel.
 *     4. Pick the folder of InDesign books when the first picker opens.
 *     5. Pick an empty output folder when the second picker opens.
 *     6. Let it run. A log file is written to the output folder.
 *
 * Tested on InDesign 2024 (macOS and Windows). Should run from CC 2019
 * forward since nothing here uses an API newer than that.
 *
 * Questions: jlewis2@olympic.edu
 */

#target indesign

(function () {
    // ---- UI pickers ---------------------------------------------------

    var inputFolder = Folder.selectDialog(
        "Pick the folder that holds your InDesign books"
    );
    if (!inputFolder) { return; }

    var outputFolder = Folder.selectDialog(
        "Pick an empty folder to write IDML + Links into"
    );
    if (!outputFolder) { return; }

    // ---- Set up the log -----------------------------------------------

    var logFile = new File(outputFolder.fsName + "/export_idml_batch.log");
    logFile.encoding = "UTF-8";
    logFile.open("w");
    var startedAt = new Date();
    logFile.writeln("# export_idml_batch log");
    logFile.writeln("# started: " + startedAt.toString());
    logFile.writeln("# input:   " + inputFolder.fsName);
    logFile.writeln("# output:  " + outputFolder.fsName);
    logFile.writeln("");

    function log(line) {
        logFile.writeln(line);
        $.writeln(line);
    }

    // ---- Walk the input tree ------------------------------------------

    var indds = [];
    function walk(folder) {
        var entries = folder.getFiles();
        for (var i = 0; i < entries.length; i++) {
            var e = entries[i];
            if (e instanceof Folder) {
                walk(e);
            } else if (e instanceof File) {
                var name = e.name.toLowerCase();
                // Skip InDesign lock files and backups.
                if (name.charAt(0) === "~" || name.indexOf(".idlk") !== -1) {
                    continue;
                }
                if (name.indexOf(".indd") === name.length - 5) {
                    indds.push(e);
                }
            }
        }
    }
    walk(inputFolder);

    log("found " + indds.length + " .indd file(s)");
    log("");

    if (indds.length === 0) {
        log("nothing to do \u2014 no .indd files under the input folder");
        logFile.close();
        alert("No .indd files were found under:\n" + inputFolder.fsName);
        return;
    }

    // ---- Safer open and export settings -------------------------------

    // Suppress every modal that might stop the batch cold: missing
    // fonts, missing links, out-of-date links, modified docs on close.
    app.scriptPreferences.userInteractionLevel = UserInteractionLevels.NEVER_INTERACT;

    var ok = 0;
    var warn = 0;
    var failed = 0;

    // ---- Per-book loop ------------------------------------------------

    for (var i = 0; i < indds.length; i++) {
        var indd = indds[i];
        var bookStartedAt = new Date();

        // Derive a book slug from the .indd's filename (stripped of
        // the extension). Preferring the filename over the parent
        // folder's name because older packages sometimes nest the
        // .indd two deep and the folder name is "Links" rather than
        // the book title.
        var slug = indd.name.replace(/\.indd$/i, "");
        slug = slug.replace(/[\\\/:*?"<>|]/g, "_");

        var bookOut = new Folder(outputFolder.fsName + "/" + slug);
        if (!bookOut.exists) { bookOut.create(); }

        var idmlOut = new File(bookOut.fsName + "/" + slug + ".idml");
        var linksOut = new Folder(bookOut.fsName + "/Links");
        if (!linksOut.exists) { linksOut.create(); }

        log("[" + (i + 1) + "/" + indds.length + "] " + indd.name);

        var doc = null;
        try {
            // showingWindow=false keeps the UI quiet and the run fast.
            doc = app.open(indd, false);
        } catch (openErr) {
            log("  ! could not open: " + openErr);
            failed += 1;
            continue;
        }

        // Export IDML.
        try {
            doc.exportFile(ExportFormat.INDESIGN_MARKUP, idmlOut);
            log("  . idml written");
        } catch (exportErr) {
            log("  ! idml export failed: " + exportErr);
            try { doc.close(SaveOptions.NO); } catch (e) {}
            failed += 1;
            continue;
        }

        // Copy the linked images.
        var linkCount = 0;
        var missingCount = 0;
        try {
            var links = doc.links;
            for (var j = 0; j < links.length; j++) {
                var link = links[j];
                var src = new File(link.filePath);
                if (!src.exists) {
                    log("  ? missing link: " + link.name);
                    missingCount += 1;
                    continue;
                }
                var dstName = src.name.replace(/[\\\/:*?"<>|]/g, "_");
                var dst = new File(linksOut.fsName + "/" + dstName);
                // De-dupe: if a link with the same filename already
                // landed from another spread, keep the first copy.
                if (dst.exists) { linkCount += 1; continue; }
                try {
                    src.copy(dst);
                    linkCount += 1;
                } catch (copyErr) {
                    log("  ! copy failed for " + link.name + ": " + copyErr);
                    missingCount += 1;
                }
            }
            log("  . " + linkCount + " link(s) copied, " + missingCount + " missing");
        } catch (linksErr) {
            log("  ! links pass failed: " + linksErr);
            missingCount += 1;
        }

        // Close without saving so the input side stays untouched.
        try {
            doc.close(SaveOptions.NO);
        } catch (closeErr) {
            log("  ! close failed: " + closeErr);
        }

        var elapsed = (new Date() - bookStartedAt) / 1000;
        log("  done in " + elapsed.toFixed(1) + "s");
        log("");

        if (missingCount > 0) { warn += 1; } else { ok += 1; }
    }

    // ---- Restore the UI level and summarize ---------------------------

    app.scriptPreferences.userInteractionLevel = UserInteractionLevels.INTERACT_WITH_ALL;

    var finishedAt = new Date();
    var totalSeconds = (finishedAt - startedAt) / 1000;

    log("# finished: " + finishedAt.toString());
    log("# total:    " + totalSeconds.toFixed(1) + "s");
    log("# books ok:          " + ok);
    log("# books with issues: " + warn);
    log("# books failed:      " + failed);
    logFile.close();

    alert(
        "Export done.\n\n" +
        ok + " book(s) exported cleanly.\n" +
        warn + " book(s) exported with missing links.\n" +
        failed + " book(s) failed to export.\n\n" +
        "Full log: " + logFile.fsName
    );
})();
