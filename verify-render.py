"""Run inside the Linux guest with access to its DRM render node."""

import ctypes as C
from pathlib import Path


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.argtypes = arguments
    function.restype = result
    return function


def render_node():
    for device in Path("/sys/bus/pci/devices").iterdir():
        if device.joinpath("vendor").read_text().strip() != "0x8086":
            continue
        if device.joinpath("device").read_text().strip() != "0x1912":
            continue
        if device.joinpath("driver").resolve().name != "i915":
            raise RuntimeError(f"{device.name} is not bound to i915")
        for node in device.joinpath("drm").glob("renderD*"):
            return Path("/dev/dri", node.name)
    raise RuntimeError("Intel HD Graphics 530 render node is missing")


def draw(gl):
    uint = C.c_uint
    integer = C.c_int
    framebuffer = uint()
    renderbuffer = uint()
    gl_framebuffer = 0x8D40
    gl_renderbuffer = 0x8D41
    gl_color_attachment0 = 0x8CE0
    gl_rgba8 = 0x8058
    gl_rgba = 0x1908
    gl_unsigned_byte = 0x1401

    bind(gl, "glGenFramebuffers", None, integer, C.POINTER(uint))(1, C.byref(framebuffer))
    bind(gl, "glBindFramebuffer", None, uint, uint)(gl_framebuffer, framebuffer)
    bind(gl, "glGenRenderbuffers", None, integer, C.POINTER(uint))(1, C.byref(renderbuffer))
    bind(gl, "glBindRenderbuffer", None, uint, uint)(gl_renderbuffer, renderbuffer)
    bind(gl, "glRenderbufferStorage", None, uint, uint, integer, integer)(
        gl_renderbuffer, gl_rgba8, 4, 4
    )
    bind(gl, "glFramebufferRenderbuffer", None, uint, uint, uint, uint)(
        gl_framebuffer, gl_color_attachment0, gl_renderbuffer, renderbuffer
    )
    status = bind(gl, "glCheckFramebufferStatus", uint, uint)(gl_framebuffer)
    if status != 0x8CD5:  # GL_FRAMEBUFFER_COMPLETE
        raise RuntimeError(f"Incomplete framebuffer: {status:#x}")

    bind(gl, "glClearColor", None, *([C.c_float] * 4))(0.25, 0.50, 0.75, 1.0)
    bind(gl, "glClear", None, uint)(0x4000)  # GL_COLOR_BUFFER_BIT
    pixel = (C.c_ubyte * 4)()
    bind(gl, "glReadPixels", None, *([integer] * 4), uint, uint, C.c_void_p)(
        2, 2, 1, 1, gl_rgba, gl_unsigned_byte, pixel
    )
    error = bind(gl, "glGetError", uint)()
    if error:
        raise RuntimeError(f"OpenGL ES error: {error:#x}")
    if any(abs(actual - expected) > 1 for actual, expected in zip(pixel, (64, 128, 191, 255))):
        raise RuntimeError(f"Unexpected framebuffer pixel: {list(pixel)}")
    print(f"Offscreen pixel: {list(pixel)}")


def verify(node):
    gbm = C.CDLL("libgbm.so.1")
    egl = C.CDLL("libEGL.so.1")
    gl = C.CDLL("libGLESv2.so.2")
    pointer = C.c_void_p
    integer = C.c_int
    uint = C.c_uint
    egl_none = 0x3038
    initialize = bind(egl, "eglInitialize", uint, pointer, C.POINTER(integer), C.POINTER(integer))
    terminate = bind(egl, "eglTerminate", uint, pointer)
    make_current = bind(egl, "eglMakeCurrent", uint, pointer, pointer, pointer, pointer)
    destroy_context = bind(egl, "eglDestroyContext", uint, pointer, pointer)

    with node.open("rb+", buffering=0) as drm:
        gbm_device = bind(gbm, "gbm_create_device", pointer, integer)(drm.fileno())
        if not gbm_device:
            raise RuntimeError(f"GBM could not open {node}")
        try:
            display = bind(egl, "eglGetPlatformDisplay", pointer, uint, pointer, pointer)(
                0x31D7, gbm_device, None  # EGL_PLATFORM_GBM_KHR
            )
            if not display or not initialize(display, None, None):
                raise RuntimeError(f"EGL could not initialize {node}")
            try:
                if not bind(egl, "eglBindAPI", uint, uint)(0x30A0):  # EGL_OPENGL_ES_API
                    raise RuntimeError("EGL could not bind OpenGL ES")
                config, count = pointer(), integer()
                attributes = (integer * 3)(0x3040, 0x0040, egl_none)  # EGL_RENDERABLE_TYPE, ES3
                choose_config = bind(
                    egl, "eglChooseConfig", uint, pointer, C.POINTER(integer),
                    C.POINTER(pointer), integer, C.POINTER(integer)
                )
                if not choose_config(display, attributes, C.byref(config), 1, C.byref(count)) or not count.value:
                    raise RuntimeError("No EGL OpenGL ES 3 config for the Intel render node")
                context = bind(egl, "eglCreateContext", pointer, pointer, pointer, pointer, C.POINTER(integer))(
                    display, config, None, (integer * 3)(0x3098, 3, egl_none)  # EGL_CONTEXT_CLIENT_VERSION
                )
                if not context:
                    raise RuntimeError("EGL could not create an OpenGL ES 3 context")
                try:
                    if not make_current(display, None, None, context):
                        raise RuntimeError("EGL could not activate the surfaceless context")
                    renderer = bind(gl, "glGetString", C.c_char_p, uint)(0x1F01)  # GL_RENDERER
                    renderer = renderer.decode() if renderer else ""
                    print(f"Render node: {node}\nOpenGL ES renderer: {renderer}")
                    if "intel" not in renderer.lower():
                        raise RuntimeError("Expected the Intel hardware renderer")
                    draw(gl)
                finally:
                    make_current(display, None, None, None)
                    destroy_context(display, context)
            finally:
                terminate(display)
        finally:
            bind(gbm, "gbm_device_destroy", None, pointer)(gbm_device)


if __name__ == "__main__":
    verify(render_node())
