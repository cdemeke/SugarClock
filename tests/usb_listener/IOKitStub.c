// Test executable only. Supply the symbols used by USBDetector's default
// initializer so its real listener runs without querying the host registry.
#include "IOKitStub.h"
#include <IOKit/IOKitLib.h>
#include <IOKit/serial/IOSerialKeys.h>
#include <assert.h>
#include <string.h>

enum { arrival = 1, removal, scan, firstService };
static struct {
    bool open, armed;
    int remaining;
    IOServiceMatchingCallback callback;
    void *context;
} iterators[firstService];

static enum FailurePoint failure;
static CFRunLoopSourceRef source;
static bool portOpen, attached, registrationFailed;
static int services, scans;

void beginListeningTest(enum FailurePoint point) {
    failure = point;
    registrationFailed = false;
    attached = false;
    scans = 0;
}

static bool failAt(enum FailurePoint point) {
    if (failure != point) return false;
    registrationFailed = true;
    failure = noFailure;
    return true;
}

int finishListeningTest(void) {
    assert(failure == noFailure && "injected failure was never reached");
    assert(!portOpen && !source && services == 0);
    for (int i = arrival; i <= scan; ++i) assert(!iterators[i].open);
    return scans;
}

void deliverAttachment(bool present) {
    io_iterator_t i = present ? arrival : removal;
    assert(portOpen && source && CFRunLoopContainsSource(CFRunLoopGetMain(), source, kCFRunLoopDefaultMode));
    assert(iterators[i].open && iterators[i].armed);
    attached = present;
    iterators[i].armed = false;
    iterators[i].remaining = 2;
    iterators[i].callback(iterators[i].context, i);
    assert(iterators[i].armed && services == 0);
}

IONotificationPortRef IONotificationPortCreate(mach_port_t mainPort) {
    assert(!portOpen);
    if (failAt(createPort)) return NULL;
    portOpen = true;
    return (IONotificationPortRef)&portOpen;
}

// Use a real run loop source to check installation. Deliver events synchronously above.
static void perform(void *info) {}

CFRunLoopSourceRef IONotificationPortGetRunLoopSource(IONotificationPortRef port) {
    assert(portOpen && !source);
    if (failAt(getSource)) return NULL;
    CFRunLoopSourceContext context = { .perform = perform };
    source = CFRunLoopSourceCreate(NULL, 0, &context);
    return source;
}

void IONotificationPortDestroy(IONotificationPortRef port) {
    assert(portOpen);
    portOpen = false;
    if (source) {
        CFRunLoopSourceInvalidate(source);
        CFRelease(source);
        source = NULL;
    }
}

CFMutableDictionaryRef IOServiceMatching(const char *name) {
    assert(!strcmp(name, kIOSerialBSDServiceValue));
    return CFDictionaryCreateMutable(NULL, 0, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
}

static void consumeMatching(CFDictionaryRef matching) {
    CFTypeRef type = CFDictionaryGetValue(matching, CFSTR(kIOSerialBSDTypeKey));
    assert(type && CFEqual(type, CFSTR(kIOSerialBSDAllTypes)));
    CFRelease(matching);
}

kern_return_t IOServiceAddMatchingNotification(IONotificationPortRef port, const io_name_t kind,
        CFDictionaryRef matching, IOServiceMatchingCallback callback, void *context, io_iterator_t *out) {
    consumeMatching(matching);
    io_iterator_t i = !strcmp(kind, kIOFirstMatchNotification) ? arrival : removal;
    assert(i == arrival || !strcmp(kind, kIOTerminatedNotification));
    assert(portOpen && !iterators[i].open && callback && context);
    if (failAt(i == arrival ? registerArrival : registerRemoval)) return KERN_FAILURE;
    *out = i;
    iterators[i].open = true;
    iterators[i].remaining = 3;
    iterators[i].callback = callback;
    iterators[i].context = context;
    return KERN_SUCCESS;
}

kern_return_t IOServiceGetMatchingServices(mach_port_t mainPort, CFDictionaryRef matching, io_iterator_t *out) {
    consumeMatching(matching);
    // A failed subscription must be unwound before the initial poll.
    if (registrationFailed) {
        assert(!portOpen && !source && !iterators[arrival].open && !iterators[removal].open);
    }
    assert(!iterators[scan].open);
    ++scans;
    *out = scan;
    iterators[scan].open = true;
    iterators[scan].remaining = attached ? 2 : 1;
    return KERN_SUCCESS;
}

io_object_t IOIteratorNext(io_iterator_t i) {
    assert(i >= arrival && i <= scan && iterators[i].open);
    if (!iterators[i].remaining) {
        // The listener must read through the terminal zero to arm notifications.
        iterators[i].armed = true;
        return IO_OBJECT_NULL;
    }
    ++services;
    return firstService + --iterators[i].remaining;
}

kern_return_t IOObjectRelease(io_object_t object) {
    if (object >= firstService) {
        assert(services > 0);
        --services;
    } else {
        assert(object >= arrival && iterators[object].open && iterators[object].armed);
        memset(&iterators[object], 0, sizeof(iterators[object]));
    }
    return KERN_SUCCESS;
}

CFTypeRef IORegistryEntryCreateCFProperty(io_registry_entry_t service, CFStringRef key,
                                         CFAllocatorRef allocator, IOOptionBits options) {
    assert(CFEqual(key, CFSTR(kIOCalloutDeviceKey)));
    assert(service == firstService || service == firstService + 1);
    return CFRetain(service == firstService ? CFSTR("/dev/cu.usbserial-initial") : CFSTR("/dev/cu.usbmodem-attach"));
}
