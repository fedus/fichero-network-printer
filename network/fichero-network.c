// Shows the Fichero A4 as a printer in the network (IPP Everywhere, AirPrint, Mopria), using PAPPL.
//
// Pages go to the Bluetooth container through a socket, fichero/service.py describes the protocol. This program doesn't know
// anything about Bluetooth or the commands of the printer.

#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <cups/cups.h>
#include <pappl/pappl.h>

#define DRIVER "fichero_a4"
#define MAKE_AND_MODEL "Fichero A4"
#define RESOURCE "/ipp/print"
#define MARGIN 200 // 2 mm, in hundredths of a millimeter: the print head is 206 mm wide
#define PAUSED (PAPPL_PREASON_OFFLINE | PAPPL_PREASON_MEDIA_EMPTY | PAPPL_PREASON_COVER_OPEN | PAPPL_PREASON_OTHER)
#define DARKNESS_LEVELS 5

typedef struct
{
    const char *name;
    const char *paper;
    int darkness;
    int port;
    const char *socket;
} settings_t;

static settings_t settings;

// The names that phones and computers see, and the ones of the Bluetooth container.
static const struct
{
    const char *type;
    const char *paper;
} papers[] = {{"continuous", "roll"}, {"stationery", "sheet"}, {"tattoo", "tattoo"}};

static const char *const sizes[] = {
    "iso_a4_210x297mm",    "iso_a5_148x210mm",      "iso_a6_105x148mm",  "iso_a7_74x105mm",   "na_letter_8.5x11in",
    "na_legal_8.5x14in",   "na_index-4x6_4x6in",    "oe_square-4x4_4x4in", "oe_4x2-label_4x2in",
};

#define COUNT(array) (sizeof(array) / sizeof((array)[0]))

static const char *type_of(const char *paper)
{
    for (size_t i = 0; i < COUNT(papers); i++)
        if (!strcmp(papers[i].paper, paper))
            return papers[i].type;
    return NULL;
}

static const char *paper_of(const char *type)
{
    for (size_t i = 0; i < COUNT(papers); i++)
        if (!strcmp(papers[i].type, type))
            return papers[i].paper;
    return settings.paper;
}

static FILE *connect_to_service(void)
{
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    snprintf(address.sun_path, sizeof(address.sun_path), "%s", settings.socket);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return NULL;
    FILE *service = connect(fd, (struct sockaddr *)&address, sizeof(address)) ? NULL : fdopen(fd, "r+");
    if (!service)
        close(fd);
    return service;
}

//
// Printing. PAPPL runs one job at a time, and calls these in order: open, start job, pages, end job, close.
//

typedef struct
{
    FILE *service;       // for the current job, NULL if it can't go on
    unsigned char *line; // of the current page
    unsigned width, height, lines;
} job_link_t;

static bool open_device(pappl_device_t *device, const char *uri, const char *name)
{
    (void)uri;
    (void)name;
    // PAPPL tries again until this works.
    FILE *service = connect_to_service();
    if (!service)
    {
        papplDeviceError(device, "The Bluetooth container doesn't answer: %s", strerror(errno));
        return false;
    }
    fclose(service);
    job_link_t *link = calloc(1, sizeof(job_link_t));
    papplDeviceSetData(device, link);
    return link != NULL;
}

static void hang_up(job_link_t *link)
{
    if (link->service)
        fclose(link->service);
    link->service = NULL;
    free(link->line);
    link->line = NULL;
}

static void close_device(pappl_device_t *device)
{
    job_link_t *link = papplDeviceGetData(device);
    if (link)
        hang_up(link);
    free(link);
    papplDeviceSetData(device, NULL);
}

static ssize_t read_device(pappl_device_t *device, void *buffer, size_t bytes)
{
    (void)device;
    (void)buffer;
    (void)bytes;
    return 0;
}

static ssize_t write_device(pappl_device_t *device, const void *buffer, size_t bytes)
{
    (void)device;
    (void)buffer;
    return (ssize_t)bytes;
}

static bool start_job(pappl_job_t *job, pappl_pr_options_t *options, pappl_device_t *device)
{
    job_link_t *link = papplDeviceGetData(device);
    hang_up(link);
    if (!(link->service = connect_to_service()))
    {
        papplLogJob(job, PAPPL_LOGLEVEL_ERROR, "The Bluetooth container doesn't answer: %s", strerror(errno));
        return false;
    }

    // PAPPL repeats images by itself. Of other documents the sender only repeats the pages if it mentions this attribute.
    bool repeated = !strncmp(papplJobGetFormat(job), "image/jpeg", 10) || !strncmp(papplJobGetFormat(job), "image/png", 9) ||
                    papplJobGetAttribute(job, "job-pages-per-set");
    int copies = repeated || options->copies < 1 ? 1 : options->copies > 99 ? 99 : options->copies;

    // "darkness_configured" goes from 0 to 100, and "print_darkness" of the job from -100 to 100 relative to that.
    int percent = options->darkness_configured + options->print_darkness;
    int darkness = (percent * (DARKNESS_LEVELS - 1) + 50) / 100;
    darkness = darkness < 0 ? 0 : darkness >= DARKNESS_LEVELS ? DARKNESS_LEVELS - 1 : darkness;

    const char *paper = paper_of(options->media.type);
    papplLogJob(job, PAPPL_LOGLEVEL_INFO, "Printing on %s, darkness %d, copies %d", paper, darkness, copies);
    fprintf(link->service, "PRINT %s %d %d\n", paper, darkness, copies);
    return true;
}

static bool start_page(pappl_job_t *job, pappl_pr_options_t *options, pappl_device_t *device, unsigned page)
{
    (void)page;
    job_link_t *link = papplDeviceGetData(device);
    const __auto_type header = &options->header;
    if (header->cupsBitsPerPixel != 8 && header->cupsBitsPerPixel != 24)
    {
        papplLogJob(job, PAPPL_LOGLEVEL_ERROR, "Unexpected kind of page, with %u bits per pixel", header->cupsBitsPerPixel);
        return false;
    }
    free(link->line);
    link->line = malloc(header->cupsWidth);
    link->width = header->cupsWidth;
    link->height = header->cupsHeight;
    link->lines = 0;
    fprintf(link->service, "PAGE %u %u %u %u\n", link->width, link->height, header->HWResolution[0], header->HWResolution[1]);
    return link->line && !ferror(link->service);
}

static bool write_line(pappl_job_t *job, pappl_pr_options_t *options, pappl_device_t *device, unsigned y, const unsigned char *line)
{
    (void)job;
    (void)y;
    job_link_t *link = papplDeviceGetData(device);
    if (link->lines == link->height)
        return true;
    link->lines++;
    if (options->header.cupsBitsPerPixel == 24)
    {
        for (unsigned x = 0; x < link->width; x++, line += 3)
            link->line[x] = (unsigned char)((299 * line[0] + 587 * line[1] + 114 * line[2] + 500) / 1000);
        line = link->line;
    }
    else if (options->header.cupsColorSpace == CUPS_CSPACE_K) // 0 is white
    {
        for (unsigned x = 0; x < link->width; x++)
            link->line[x] = 255 - line[x];
        line = link->line;
    }
    return fwrite(line, 1, link->width, link->service) == link->width;
}

static bool end_page(pappl_job_t *job, pappl_pr_options_t *options, pappl_device_t *device, unsigned page)
{
    (void)options;
    (void)page;
    job_link_t *link = papplDeviceGetData(device);
    memset(link->line, 255, link->width);
    for (; link->lines < link->height; link->lines++)
        fwrite(link->line, 1, link->width, link->service);
    if (fflush(link->service))
    {
        papplLogJob(job, PAPPL_LOGLEVEL_ERROR, "Lost the Bluetooth container");
        return false;
    }
    return true;
}

static pappl_preason_t reason_of(const char *word)
{
    return !strcmp(word, "offline") ? PAPPL_PREASON_OFFLINE
         : !strcmp(word, "paper")   ? PAPPL_PREASON_MEDIA_EMPTY
         : !strcmp(word, "cover")   ? PAPPL_PREASON_COVER_OPEN
                                    : PAPPL_PREASON_OTHER;
}

// Waits until all pages came out. Returns false if they didn't, or if the job was cancelled.
static bool wait_until_printed(pappl_job_t *job, job_link_t *link)
{
    pappl_printer_t *printer = papplJobGetPrinter(job);
    int fd = fileno(link->service);
    char answer[256];
    size_t length = 0;
    while (!papplJobIsCanceled(job) && papplSystemIsRunning(papplPrinterGetSystem(printer)))
    {
        struct pollfd waiting = {.fd = fd, .events = POLLIN};
        if (poll(&waiting, 1, 500) <= 0)
            continue;
        if (read(fd, answer + length, 1) != 1)
        {
            papplLogJob(job, PAPPL_LOGLEVEL_ERROR, "Lost the Bluetooth container");
            return false;
        }
        if (answer[length] != '\n')
        {
            length += length < sizeof(answer) - 2;
            continue;
        }
        answer[length] = '\0';
        length = 0;
        if (!strcmp(answer, "DONE"))
            return true;
        if (!strncmp(answer, "FAIL ", 5))
        {
            papplLogJob(job, PAPPL_LOGLEVEL_ERROR, "%s", answer + 5);
            papplJobSetMessage(job, "%s", answer + 5);
            return false;
        }
        papplPrinterSetReasons(printer, !strncmp(answer, "WAIT ", 5) ? reason_of(answer + 5) : PAPPL_PREASON_NONE, PAUSED);
    }
    return false;
}

static bool end_job(pappl_job_t *job, pappl_pr_options_t *options, pappl_device_t *device)
{
    (void)options;
    job_link_t *link = papplDeviceGetData(device);
    bool printed = false;
    if (!papplJobIsCanceled(job) && fputs("END\n", link->service) >= 0 && !fflush(link->service))
        printed = wait_until_printed(job, link);
    papplPrinterSetReasons(papplJobGetPrinter(job), PAPPL_PREASON_NONE, PAUSED);
    hang_up(link); // cancels what is left
    return printed;
}

//
// What the printer can do.
//

static bool describe_printer(pappl_system_t *system, const char *driver, const char *uri, const char *id,
                             pappl_pr_driver_data_t *data, ipp_t **attributes, void *extra)
{
    (void)system;
    (void)uri;
    (void)id;
    (void)attributes;
    (void)extra;
    if (strcmp(driver, DRIVER))
        return false;

    data->rstartjob_cb = start_job;
    data->rstartpage_cb = start_page;
    data->rwriteline_cb = write_line;
    data->rendpage_cb = end_page;
    data->rendjob_cb = end_job;

    papplCopyString(data->make_and_model, MAKE_AND_MODEL, sizeof(data->make_and_model));
    data->kind = PAPPL_KIND_DOCUMENT;
    data->ppm = 2;
    data->orient_default = IPP_ORIENT_NONE;
    data->quality_default = IPP_QUALITY_NORMAL;
    // Ubuntu 24.04 sends color although we only ask for gray (raster_types, ppm_color). PAPPL would refuse that without "color".
    data->color_supported = PAPPL_COLOR_MODE_AUTO | PAPPL_COLOR_MODE_COLOR | PAPPL_COLOR_MODE_MONOCHROME;
    data->color_default = PAPPL_COLOR_MODE_MONOCHROME;
    data->sides_supported = data->sides_default = PAPPL_SIDES_ONE_SIDED;

    // Gray, so that the dots are made in one place. The first resolution is that of the printer, but not every phone knows it.
    data->raster_types = PAPPL_PWG_RASTER_TYPE_SGRAY_8;
    data->num_resolution = 2;
    data->x_resolution[0] = data->y_resolution[0] = 203;
    data->x_resolution[1] = data->y_resolution[1] = 300;
    data->x_default = data->y_default = 203;

    data->left_right = data->bottom_top = MARGIN;
    data->num_media = COUNT(sizes);
    memcpy(data->media, sizes, sizeof(sizes));
    data->num_type = COUNT(papers);
    for (size_t i = 0; i < COUNT(papers); i++)
        data->type[i] = papers[i].type;
    data->num_source = 1;
    data->source[0] = "main";

    pappl_media_col_t *media = &data->media_default;
    papplCopyString(media->size_name, sizes[0], sizeof(media->size_name));
    papplCopyString(media->source, data->source[0], sizeof(media->source));
    papplCopyString(media->type, type_of(settings.paper), sizeof(media->type));
    media->size_width = 21000;
    media->size_length = 29700;
    media->left_margin = media->right_margin = media->top_margin = media->bottom_margin = MARGIN;
    data->media_ready[0] = *media;

    data->darkness_supported = DARKNESS_LEVELS;
    data->darkness_configured = settings.darkness * 100 / (DARKNESS_LEVELS - 1);
    return true;
}

//
// Announcing the printer: the Bluetooth container does that, because it has access to the host.
//

static void write_detail(FILE *service, ipp_t *attributes, const char *key, const char *attribute, size_t skip)
{
    ipp_attribute_t *found = ippFindAttribute(attributes, attribute, IPP_TAG_ZERO);
    if (!found)
        return;
    char values[251] = ""; // one entry has 255 characters at most
    size_t length = 0;
    for (int i = 0; i < (int)ippGetCount(found); i++)
    {
        const char *value = ippGetString(found, i, NULL);
        if (!value || strlen(value) < skip || !strcmp(value, "application/octet-stream"))
            continue;
        value += skip;
        if (length + strlen(value) + strlen(key) + 2 > sizeof(values))
            break;
        length += (size_t)snprintf(values + length, sizeof(values) - length, "%s%s", length ? "," : "", value);
    }
    fprintf(service, "%s=%s\n", key, values);
}

static ipp_t *ask_ourselves(void)
{
    http_t *http = httpConnect2("127.0.0.1", settings.port, NULL, AF_INET, HTTP_ENCRYPTION_IF_REQUESTED, 1, 5000, NULL);
    if (!http)
        return NULL;
    char uri[256];
    httpAssembleURI(HTTP_URI_CODING_ALL, uri, sizeof(uri), "ipp", NULL, "localhost", settings.port, RESOURCE);
    ipp_t *request = ippNewRequest(IPP_OP_GET_PRINTER_ATTRIBUTES);
    ippAddString(request, IPP_TAG_OPERATION, IPP_TAG_URI, "printer-uri", NULL, uri);
    ipp_t *response = cupsDoRequest(http, request, RESOURCE);
    httpClose(http);
    if (response && ippGetStatusCode(response) >= IPP_STATUS_ERROR_BAD_REQUEST)
    {
        ippDelete(response);
        response = NULL;
    }
    return response;
}

static void *announce(void *data)
{
    pappl_system_t *system = data;
    bool complained = false;
    for (;; sleep(3))
    {
        ipp_t *attributes = ask_ourselves();
        if (!attributes)
            continue;
        FILE *service = connect_to_service();
        if (!service)
        {
            if (!complained)
                papplLog(system, PAPPL_LOGLEVEL_WARN, "Waiting for the Bluetooth container");
            complained = true;
            ippDelete(attributes);
            continue;
        }
        complained = false;
        fprintf(service, "ANNOUNCE %d\n%s\n", settings.port, settings.name);
        fprintf(service, "txtvers=1\nqtotal=1\nrp=%s\nty=%s\nproduct=(%s)\nnote=\npriority=50\n", RESOURCE + 1, MAKE_AND_MODEL,
                MAKE_AND_MODEL);
        write_detail(service, attributes, "pdl", "document-format-supported", 0);
        write_detail(service, attributes, "UUID", "printer-uuid", strlen("urn:uuid:"));
        write_detail(service, attributes, "URF", "urf-supported", 0);
        write_detail(service, attributes, "kind", "printer-kind", 0);
        fputs("Color=F\nDuplex=F\nScan=F\nFax=F\nPaperMax=legal-A4\nmopria-certified=1.3\nEND\n", service);
        fflush(service);
        ippDelete(attributes);
        fgetc(service); // returns when the other container stops
        fclose(service);
    }
    return NULL;
}

static const char *setting(const char *name, const char *otherwise)
{
    const char *value = getenv(name);
    return value && *value ? value : otherwise;
}

int main(void)
{
    settings.name = setting("FICHERO_NAME", MAKE_AND_MODEL);
    settings.paper = setting("FICHERO_PAPER", "roll");
    settings.darkness = atoi(setting("FICHERO_DARKNESS", "2"));
    settings.port = atoi(setting("FICHERO_PORT", "8631"));
    settings.socket = setting("FICHERO_SOCKET", "/run/fichero/socket");
    if (!type_of(settings.paper) || settings.darkness < 0 || settings.darkness >= DARKNESS_LEVELS)
    {
        fputs("FICHERO_PAPER has to be roll, sheet or tattoo, and FICHERO_DARKNESS between 0 and 4\n", stderr);
        return 1;
    }
    signal(SIGPIPE, SIG_IGN);

    // No web page and no encryption: there is nothing to set up, and a certificate that nobody knows only causes warnings.
    pappl_system_t *system = papplSystemCreate(PAPPL_SOPTIONS_NO_TLS, settings.name, settings.port, NULL, "/tmp", "-",
                                               strcmp(setting("FICHERO_LOG", "info"), "debug") ? PAPPL_LOGLEVEL_INFO : PAPPL_LOGLEVEL_DEBUG, NULL, false);
    if (!system)
        return 1;
    papplSystemAddListeners(system, NULL);

    pappl_pr_driver_t driver = {.name = DRIVER, .description = MAKE_AND_MODEL, .device_id = "MFG:Fichero;MDL:A4;"};
    papplSystemSetPrinterDrivers(system, 1, &driver, NULL, NULL, describe_printer, NULL);
    papplDeviceAddScheme("fichero", PAPPL_DEVTYPE_CUSTOM_LOCAL, NULL, open_device, close_device, read_device, write_device,
                         NULL, NULL);
    pappl_printer_t *printer = papplPrinterCreate(system, 0, settings.name, DRIVER, driver.device_id, "fichero://printer/");
    if (!printer)
        return 1;
    papplPrinterSetMaxActiveJobs(printer, 20);

    pthread_t announcer;
    if (pthread_create(&announcer, NULL, announce, system))
        return 1;
    papplSystemRun(system);
    return 0;
}
