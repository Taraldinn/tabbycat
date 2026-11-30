from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('saas', '0002_platformconfig_smtp'),
    ]

    operations = [
        migrations.AddField(
            model_name='platformconfig',
            name='footer_brand_name',
            field=models.CharField(
                default='Tabbycat SaaS',
                help_text='Brand name displayed in the landing and tenant footers.',
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_tagline',
            field=models.CharField(
                blank=True,
                default='Multi-Tenant Debate Tabulation Platform',
                help_text='Short tagline shown next to the brand name in the SaaS landing footer.',
                max_length=255,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_description',
            field=models.TextField(
                blank=True,
                default='',
                help_text='Optional description shown in the left column of the tenant tournament footer.',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_promo_heading',
            field=models.CharField(
                blank=True,
                default='Still timing debates with the stopwatch app?',
                help_text='Heading for the middle column in the tenant tournament footer.',
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_promo_text',
            field=models.TextField(
                blank=True,
                default='',
                help_text='Custom text for the middle column in the tenant footer (leave blank to use default timekeeping links).',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_org_heading',
            field=models.CharField(
                blank=True,
                default='Our Organisation',
                help_text='Heading for the organisation column in the tenant footer.',
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_org_name',
            field=models.CharField(
                blank=True,
                default='Tabbycat Debate Association',
                help_text='Organisation name linked in the footer.',
                max_length=120,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_org_url',
            field=models.URLField(
                blank=True,
                default='https://tabbycat-debate.org/',
                help_text='Organisation website URL.',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_org_text',
            field=models.TextField(
                blank=True,
                default='',
                help_text='Optional custom organisation description (leave blank to use default).',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_support_email',
            field=models.EmailField(
                blank=True,
                default='',
                help_text='Optional support email shown in the footer.',
                max_length=254,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_support_url',
            field=models.URLField(
                blank=True,
                default='https://tabbycat.readthedocs.io/en/stable/about/support.html',
                help_text='Support link URL (leave blank to hide).',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_docs_url',
            field=models.URLField(
                blank=True,
                default='https://tabbycat.readthedocs.io/en/stable/',
                help_text='Documentation link URL (leave blank to hide).',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_github_url',
            field=models.URLField(
                blank=True,
                default='https://github.com/TabbycatDebate/tabbycat/',
                help_text='GitHub link URL (leave blank to hide).',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_facebook_url',
            field=models.URLField(
                blank=True,
                default='https://www.facebook.com/TabbycatDebate/',
                help_text='Facebook link URL (leave blank to hide).',
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_copyright',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Optional copyright / bottom notice shown in the footer.',
                max_length=255,
            ),
        ),
        migrations.AddField(
            model_name='platformconfig',
            name='footer_show_tabbycat_credits',
            field=models.BooleanField(
                default=True,
                help_text='Show Tabbycat version, OpenCollective donation text, and "Set Up A Copy" link in the tenant footer.',
            ),
        ),
    ]
